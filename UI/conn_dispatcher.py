"""UI 侧 Agent 管道的单 Reader 消息分发器。"""

import queue
import threading

from UACom.AG_UI_protocol import message_from_dict
from Common.debug_log import debug

# 哨兵对象：读循环遇到管道断开时推入队列，recv_agent 据此感知连接已死。
_DISCONNECTED = object()


class AgentConnDispatcher:
    """兼容协议对象及字典消息，确保只有一个线程读取 Pipe。"""

    def __init__(self, conn, *, poll_interval: float = 0.05):
        self._conn = conn
        self._poll_interval = poll_interval
        self._messages: queue.Queue = queue.Queue()
        self._stop = threading.Event()
        self._send_lock = threading.Lock()
        # 专用的定时器唤醒与注册回调，用于物理隔离定时唤醒信号与业务消息，杜绝抢包死锁！
        self.on_timer_wakeup = None
        self.on_timer_registered = None
        self.on_timer_cancelled = None
        # 连接是否已断开（agent 崩溃 / 管道 EOF）。供 recv_agent 区分
        # “暂时无消息”与“连接已死，不会再有消息”，避免 UI 永久空转。
        self._disconnected = threading.Event()
        self._thread = threading.Thread(
            target=self._read_loop,
            name="UI-Agent-Reader",
            daemon=True,
        )

    def start(self) -> None:
        if not self._thread.is_alive():
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def send(self, msg, *, agent_id: str | None = None) -> None:
        if agent_id is not None and hasattr(msg, "agent_id"):
            msg.agent_id = agent_id
        if hasattr(msg, "direction") and not msg.direction:
            msg.direction = "U2A"
        with self._send_lock:
            self._conn.send(msg)

    def recv_agent(
        self,
        timeout: float | None = None,
        *,
        agent_id: str | None = None,
    ) -> object | None:
        try:
            while True:
                # 阻塞读队列：只要有消息立刻返回；否则在超时后返回 None，
                # 让上层循环得以刷新 Live 界面、轮询热键。一旦连接断开，
                # _disconnected 置位并唤醒本阻塞，recv_agent 据此抛错。
                msg = self._messages.get(timeout=timeout)
                if msg is _DISCONNECTED:
                    # 管道已断：把哨兵放回，保证后续调用也能感知断开。
                    self._messages.put(_DISCONNECTED)
                    raise ConnectionError("UI-Agent 管道已断开")
                if (
                    not agent_id
                    or getattr(msg, "agent_id", "") in ("", agent_id)
                ):
                    return msg
                debug(
                    f"UI 忽略其他 Agent 消息: "
                    f"{getattr(msg, 'agent_id', '')}",
                    "warning",
                )
        except queue.Empty:
            return None

    def _read_loop(self) -> None:
        try:
            while not self._stop.is_set():
                if not self._conn.poll(self._poll_interval):
                    continue
                msg = self._conn.recv()
                if isinstance(msg, dict):
                    msg = message_from_dict(msg)
                if getattr(msg, "type", None) in {
                    "A2U_DEBUG_MESSAGE",
                    "A2U_AGENT_DEBUG_MESSAGE",
                }:
                    continue

                # 如果是定时器唤醒消息，直接触发回调处理（不放入主消息队列，防止与 recv_agent 抢包形成死锁）
                if getattr(msg, "type", None) == "A2U_TIMER_WAKEUP":
                    if self.on_timer_wakeup:
                        try:
                            self.on_timer_wakeup(msg)
                        except Exception as e:
                            debug(f"执行定时器唤醒回调异常: {e}", "warning")
                    continue

                if getattr(msg, "type", None) == "A2U_TIMER_REGISTERED":
                    if self.on_timer_registered:
                        try:
                            self.on_timer_registered(msg)
                        except Exception as e:
                            debug(f"执行定时器注册回调异常: {e}", "warning")
                    continue

                if getattr(msg, "type", None) == "A2U_TIMER_CANCELLED":
                    if self.on_timer_cancelled:
                        try:
                            self.on_timer_cancelled(msg)
                        except Exception as e:
                            debug(f"执行定时器注销回调异常: {e}", "warning")
                    continue

                self._messages.put(msg)
        except (EOFError, OSError, ConnectionError) as exc:
            if not self._stop.is_set():
                debug(f"UI Agent 连接已断开: {exc}", "error")
            # 置位断开标志，并推入哨兵唤醒可能正阻塞在 get() 的 recv_agent。
            self._disconnected.set()
            self._messages.put(_DISCONNECTED)