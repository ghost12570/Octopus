"""Agent/UI 双向进程通信。

每个连接只有一个 Reader 线程负责 ``recv``，然后按 ``agent_id`` 和
``correlation_id`` 分发，避免多个线程抢读导致消息串线。
"""

from __future__ import annotations

import threading
from collections import defaultdict, deque
from enum import Enum
from multiprocessing.connection import Connection
from typing import Callable, Generic, Mapping, TypeVar

from Common.debug_log import debug

try:
    from .AG_UI_protocol import ProtocolMessage, message_from_dict
except ImportError:  # 兼容把 UACom 目录直接加入 sys.path 的旧启动方式
    from AG_UI_protocol import ProtocolMessage, message_from_dict


T = TypeVar("T", bound=ProtocolMessage)
DoneCallback = Callable[["ResponseFuture[ProtocolMessage]"], None]


class EndpointRole(str, Enum):
    AGENT = "agent"
    UI = "ui"


class WaitMode(str, Enum):
    SYNC = "sync"
    ASYNC = "async"


class CommunicationClosedError(ConnectionError):
    pass


class ResponseFuture(Generic[T]):
    """非阻塞等待句柄；完成时设置 Event，并依次调用回调。"""

    def __init__(self, request_id: str, agent_id: str) -> None:
        self.request_id = request_id
        self.agent_id = agent_id
        self.completed = threading.Event()
        self._result: T | None = None
        self._exception: BaseException | None = None
        self._callbacks: list[DoneCallback] = []
        self._lock = threading.Lock()

    def done(self) -> bool:
        return self.completed.is_set()

    def result(self, timeout: float | None = None) -> T:
        if not self.completed.wait(timeout):
            raise TimeoutError(
                f"等待响应超时: agent_id={self.agent_id!r}, request_id={self.request_id}"
            )
        if self._exception is not None:
            raise self._exception
        if self._result is None:
            raise CommunicationClosedError("通信已结束，未收到响应")
        return self._result

    def add_done_callback(self, callback: DoneCallback) -> "ResponseFuture[T]":
        call_now = False
        with self._lock:
            if self.done():
                call_now = True
            else:
                self._callbacks.append(callback)
        if call_now:
            callback(self)  # type: ignore[arg-type]
        return self

    def _set_result(self, result: T) -> None:
        self._finish(result=result)

    def _set_exception(self, exception: BaseException) -> None:
        self._finish(exception=exception)

    def _finish(
        self,
        *,
        result: T | None = None,
        exception: BaseException | None = None,
    ) -> None:
        with self._lock:
            if self.done():
                return
            self._result = result
            self._exception = exception
            callbacks = tuple(self._callbacks)
            self._callbacks.clear()
            self.completed.set()
        for callback in callbacks:
            try:
                callback(self)  # type: ignore[arg-type]
            except Exception as exc:
                debug(f"通信完成回调执行失败: {exc}", "error")


class BidirectionalCommunicator:
    """可在 Agent 端或 UI 端使用的统一通信端点。"""

    def __init__(
        self,
        conn: Connection,
        role: EndpointRole | str,
        *,
        agent_id: str = "",
        poll_interval: float = 0.05,
        auto_start: bool = True,
    ) -> None:
        self.conn = conn
        self.role = EndpointRole(role)
        self.agent_id = agent_id
        self.poll_interval = poll_interval
        self._send_lock = threading.Lock()
        self._state_lock = threading.RLock()
        self._incoming_ready = threading.Condition(self._state_lock)
        self._incoming: deque[ProtocolMessage] = deque()
        self._pending: dict[tuple[str, str], ResponseFuture[ProtocolMessage]] = {}
        self._response_backlog: dict[
            tuple[str, str], deque[ProtocolMessage]
        ] = defaultdict(deque)
        self._stop = threading.Event()
        self._started = False
        self._reader = threading.Thread(
            target=self._read_loop,
            name=f"UACom-{self.role.value}-{agent_id or 'all'}",
            daemon=True,
        )
        if auto_start:
            self.start()

    def start(self) -> None:
        with self._state_lock:
            if self._started:
                return
            self._started = True
            self._reader.start()

    def close(self) -> None:
        self._stop.set()
        error = CommunicationClosedError("通信端点已关闭")
        with self._incoming_ready:
            pending = tuple(self._pending.values())
            self._pending.clear()
            self._incoming_ready.notify_all()
        for future in pending:
            future._set_exception(error)

    def send(
        self,
        message: T,
        *,
        agent_id: str | None = None,
    ) -> T:
        """发送任意方向消息，返回已补齐信封字段的原对象。"""
        if self._stop.is_set():
            raise CommunicationClosedError("通信端点已关闭")
        if agent_id is not None:
            message.agent_id = agent_id
        elif not message.agent_id and self.agent_id:
            message.agent_id = self.agent_id
        if not message.direction:
            message.direction = (
                "A2U" if self.role is EndpointRole.AGENT else "U2A"
            )
        with self._send_lock:
            self.conn.send(message)
        return message

    def reply(
        self,
        request: ProtocolMessage,
        response: T,
    ) -> T:
        """响应请求，自动设置 agent_id/correlation_id。"""
        request.make_response(response)
        if not response.agent_id and self.agent_id:
            response.agent_id = self.agent_id
        return self.send(response)

    def wait_response(
        self,
        request: ProtocolMessage | str,
        *,
        agent_id: str | None = None,
        mode: WaitMode | str = WaitMode.SYNC,
        timeout: float | None = None,
        callback: DoneCallback | None = None,
    ) -> ProtocolMessage | ResponseFuture[ProtocolMessage]:
        """等待指定请求的响应。

        SYNC 会阻塞；``timeout=None`` 即一直等待。ASYNC 立即返回 Future，
        可通过 ``completed`` Event 或 ``add_done_callback`` 接收完成提醒。
        """
        request_id = request if isinstance(request, str) else request.eventid
        target_agent = (
            agent_id
            if agent_id is not None
            else getattr(request, "agent_id", "") or self.agent_id
        )
        key = (target_agent, request_id)
        future = ResponseFuture[ProtocolMessage](request_id, target_agent)
        if callback is not None:
            future.add_done_callback(callback)

        with self._state_lock:
            backlog = self._response_backlog.get(key)
            if backlog:
                response = backlog.popleft()
                if not backlog:
                    self._response_backlog.pop(key, None)
                future._set_result(response)
            else:
                if key in self._pending:
                    raise RuntimeError(f"请求已在等待响应: {key}")
                self._pending[key] = future

        wait_mode = WaitMode(mode)
        if wait_mode is WaitMode.ASYNC:
            return future
        try:
            return future.result(timeout)
        except TimeoutError:
            with self._state_lock:
                if self._pending.get(key) is future:
                    self._pending.pop(key, None)
            raise

    def receive(
        self,
        *,
        agent_id: str | None = None,
        timeout: float | None = None,
    ) -> ProtocolMessage | None:
        """接收普通消息；UI 可传 agent_id 只取某个 Agent 的消息。"""
        target_agent = self.agent_id if agent_id is None else agent_id

        def find_message() -> ProtocolMessage | None:
            for index, message in enumerate(self._incoming):
                if not target_agent or message.agent_id in ("", target_agent):
                    del self._incoming[index]
                    return message
            return None

        with self._incoming_ready:
            message = find_message()
            if message is not None:
                return message
            if timeout == 0:
                return None
            if not self._incoming_ready.wait_for(
                lambda: self._stop.is_set() or any(
                    not target_agent or item.agent_id in ("", target_agent)
                    for item in self._incoming
                ),
                timeout=timeout,
            ):
                return None
            return find_message()

    def _read_loop(self) -> None:
        try:
            while not self._stop.is_set():
                if not self.conn.poll(self.poll_interval):
                    continue
                raw_message = self.conn.recv()
                message = (
                    message_from_dict(raw_message)
                    if isinstance(raw_message, dict)
                    else raw_message
                )
                if not isinstance(message, ProtocolMessage):
                    debug(f"忽略非协议消息: {type(message)!r}", "warning")
                    continue
                if (
                    self.role is EndpointRole.AGENT
                    and self.agent_id
                    and message.agent_id not in ("", self.agent_id)
                ):
                    debug(
                        f"忽略发给其他 Agent 的消息: {message.agent_id}",
                        "warning",
                    )
                    continue
                self._dispatch(message)
        except (EOFError, OSError, ConnectionError) as exc:
            if not self._stop.is_set():
                debug(f"通信连接已断开: {exc}", "error")
        except Exception as exc:
            debug(f"通信 Reader 异常: {exc}", "error")
        finally:
            self.close()

    def _dispatch(self, message: ProtocolMessage) -> None:
        response_id = message.correlation_id
        if response_id is None and message.is_response:
            response_id = message.eventid  # 兼容旧协议：响应复用请求 eventid

        with self._incoming_ready:
            if response_id is not None:
                key = (message.agent_id or self.agent_id, response_id)
                future = self._pending.pop(key, None)
                if future is None and key[0]:
                    # 单 Agent 旧调用可能未填写 agent_id；eventid 仍能唯一关联。
                    future = self._pending.pop(("", response_id), None)
                if future is not None:
                    future._set_result(message)
                    return
                self._response_backlog[key].append(message)
            self._incoming.append(message)
            self._incoming_ready.notify_all()


class MultiAgentCommunicator:
    """UI 侧多 Agent 连接管理器；每个 Agent 独占一条 Pipe。"""

    def __init__(
        self,
        connections: Mapping[str, Connection] | None = None,
        *,
        role: EndpointRole | str = EndpointRole.UI,
    ) -> None:
        self.role = EndpointRole(role)
        self._endpoints: dict[str, BidirectionalCommunicator] = {}
        self._lock = threading.RLock()
        for agent_id, conn in (connections or {}).items():
            self.register_agent(agent_id, conn)

    @property
    def agent_ids(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(self._endpoints)

    def register_agent(
        self,
        agent_id: str,
        conn: Connection,
    ) -> BidirectionalCommunicator:
        if not agent_id:
            raise ValueError("多 Agent 模式必须提供非空 agent_id")
        endpoint = BidirectionalCommunicator(
            conn,
            self.role,
            agent_id=agent_id,
        )
        with self._lock:
            old_endpoint = self._endpoints.pop(agent_id, None)
            self._endpoints[agent_id] = endpoint
        if old_endpoint is not None:
            old_endpoint.close()
        return endpoint

    def unregister_agent(self, agent_id: str) -> None:
        with self._lock:
            endpoint = self._endpoints.pop(agent_id, None)
        if endpoint is not None:
            endpoint.close()

    def close(self) -> None:
        with self._lock:
            endpoints = tuple(self._endpoints.values())
            self._endpoints.clear()
        for endpoint in endpoints:
            endpoint.close()

    def _get_endpoint(self, agent_id: str) -> BidirectionalCommunicator:
        if not agent_id:
            raise ValueError("多 Agent 模式必须指定 agent_id")
        with self._lock:
            try:
                return self._endpoints[agent_id]
            except KeyError as exc:
                raise KeyError(f"Agent 尚未注册: {agent_id}") from exc

    def send(
        self,
        message: T,
        *,
        agent_id: str | None = None,
    ) -> T:
        target_agent = agent_id or message.agent_id
        return self._get_endpoint(target_agent).send(
            message,
            agent_id=target_agent,
        )

    def reply(self, request: ProtocolMessage, response: T) -> T:
        return self._get_endpoint(request.agent_id).reply(request, response)

    def wait_response(
        self,
        request: ProtocolMessage | str,
        *,
        agent_id: str | None = None,
        mode: WaitMode | str = WaitMode.SYNC,
        timeout: float | None = None,
        callback: DoneCallback | None = None,
    ) -> ProtocolMessage | ResponseFuture[ProtocolMessage]:
        target_agent = (
            agent_id
            if agent_id is not None
            else getattr(request, "agent_id", "")
        )
        return self._get_endpoint(target_agent).wait_response(
            request,
            agent_id=target_agent,
            mode=mode,
            timeout=timeout,
            callback=callback,
        )

    def receive(
        self,
        *,
        agent_id: str,
        timeout: float | None = None,
    ) -> ProtocolMessage | None:
        return self._get_endpoint(agent_id).receive(timeout=timeout)


Communicator = BidirectionalCommunicator | MultiAgentCommunicator
_default: Communicator | None = None
_default_lock = threading.Lock()


def initialize_communication(
    conn: Connection,
    role: EndpointRole | str,
    *,
    agent_id: str = "",
) -> BidirectionalCommunicator:
    """初始化当前进程的默认通信端点。"""
    global _default
    with _default_lock:
        if _default is not None:
            _default.close()
        _default = BidirectionalCommunicator(conn, role, agent_id=agent_id)
        return _default


def initialize_multi_agent_communication(
    connections: Mapping[str, Connection] | None = None,
    *,
    role: EndpointRole | str = EndpointRole.UI,
) -> MultiAgentCommunicator:
    """初始化多 Agent 默认端点；之后可继续调用 register_agent 动态扩容。"""
    global _default
    with _default_lock:
        if _default is not None:
            _default.close()
        hub = MultiAgentCommunicator(connections, role=role)
        _default = hub
        return hub


def get_communicator() -> Communicator:
    if _default is None:
        raise RuntimeError("通信尚未初始化，请先调用 initialize_communication")
    return _default


def A2U_SendMessage(
    message: T,
    *,
    agent_id: str | None = None,
) -> T:
    """Agent 向 UI 发送消息。"""
    return get_communicator().send(message, agent_id=agent_id)


def U2A_SendMessage(
    message: T,
    *,
    agent_id: str | None = None,
) -> T:
    """UI 向 Agent 发送消息。"""
    return get_communicator().send(message, agent_id=agent_id)


def U2A_SendResponse(request: ProtocolMessage, response: T) -> T:
    """UI 响应 Agent 请求。"""
    return get_communicator().reply(request, response)


def A2U_SendResponse(request: ProtocolMessage, response: T) -> T:
    """Agent 响应 UI 请求（双向协议的对称接口）。"""
    return get_communicator().reply(request, response)


def A2U_WaitResponse(
    request: ProtocolMessage | str,
    *,
    agent_id: str | None = None,
    asynchronous: bool = False,
    timeout: float | None = None,
    callback: DoneCallback | None = None,
) -> ProtocolMessage | ResponseFuture[ProtocolMessage]:
    """等待 Agent→UI 请求的 UI 响应。"""
    return get_communicator().wait_response(
        request,
        agent_id=agent_id,
        mode=WaitMode.ASYNC if asynchronous else WaitMode.SYNC,
        timeout=timeout,
        callback=callback,
    )


def U2A_WaitResponse(
    request: ProtocolMessage | str,
    *,
    agent_id: str | None = None,
    asynchronous: bool = False,
    timeout: float | None = None,
    callback: DoneCallback | None = None,
) -> ProtocolMessage | ResponseFuture[ProtocolMessage]:
    """等待 UI→Agent 请求的 Agent 响应。"""
    return get_communicator().wait_response(
        request,
        agent_id=agent_id,
        mode=WaitMode.ASYNC if asynchronous else WaitMode.SYNC,
        timeout=timeout,
        callback=callback,
    )