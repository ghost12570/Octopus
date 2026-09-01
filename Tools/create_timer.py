import threading
import uuid
import time
from UACom import AG_UI_protocol as aup
from Common.debug_log import debug

class TimerManager:
    """管理在 Agent 侧注册的后台多线程定时器。"""

    _instance = None
    _lock = threading.Lock()

    def __new__(cls, *args, **kwargs):
        with cls._lock:
            if cls._instance is None:
                cls._instance = super(TimerManager, cls).__new__(cls)
                cls._instance._timers = {}
                cls._instance._manager_lock = threading.Lock()
            return cls._instance

    def register_timer(self, session_id: str, delay_seconds: float, prompt: str, pipe_conn) -> str:
        """注册一个定时器，并在到期后唤醒 UI"""
        timer_id = str(uuid.uuid4())
        started_at = time.time()

        def _on_time_reached():
            with self._manager_lock:
                if timer_id not in self._timers:
                    return
                self._timers.pop(timer_id, None)

            debug(f"定时器到期触发：id={timer_id}, session_id={session_id}, delay={delay_seconds}s")
            try:
                # 定时器触发时，向 UI 投递 TimerWakeup 消息
                wakeup_msg = aup.TimerWakeup(
                    session_id=session_id,
                    prompt=prompt,
                    timer_id=timer_id
                )
                wakeup_msg.direction = "A2U"
                pipe_conn.send(wakeup_msg)
                debug(f"已向 UI 发送 TimerWakeup 消息 (id={timer_id})")
            except Exception as e:
                debug(f"定时器触发后向 UI 投递 Wakeup 消息失败: {e}", "error")

        # 启动 Python 守护线程 Timer
        timer = threading.Timer(delay_seconds, _on_time_reached)
        timer.daemon = True

        timer_info = {
            "timer": timer,
            "started_at": started_at,
            "delay_seconds": delay_seconds,
            "prompt": prompt,
            "session_id": session_id,
            "pipe_conn": pipe_conn
        }

        with self._manager_lock:
            self._timers[timer_id] = timer_info
            timer.start()

        # 💡 主动向 UI 投递注册通知，使得 UI 端能在内存中完美挂载倒计时状态！
        try:
            reg_msg = aup.TimerRegistered(
                timer_id=timer_id,
                session_id=session_id,
                delay_seconds=delay_seconds,
                prompt=prompt,
                started_at=started_at
            )
            reg_msg.direction = "A2U"
            pipe_conn.send(reg_msg)
            debug(f"已向 UI 发送 TimerRegistered 通知消息 (id={timer_id})")
        except Exception as e:
            debug(f"向 UI 发送 TimerRegistered 失败 (不影响定时器后台执行): {e}", "warning")

        debug(f"成功注册 Agent 侧 Timer: id={timer_id}, delay={delay_seconds}s")
        return timer_id

    def cancel_timer(self, timer_id: str) -> bool:
        """中途强行终止定时器后台线程，并向 UI 端同步注销通知"""
        with self._manager_lock:
            timer_info = self._timers.pop(timer_id, None)
            if not timer_info:
                return False

            # 停止 Python 定时线程
            try:
                timer_info["timer"].cancel()
            except Exception:
                pass

            # 向 UI 端投递 Cancel 广播
            try:
                pipe_conn = timer_info["pipe_conn"]
                cancel_msg = aup.TimerCancelled(timer_id=timer_id)
                cancel_msg.direction = "A2U"
                pipe_conn.send(cancel_msg)
                debug(f"已向 UI 发送 TimerCancelled 销毁消息 (id={timer_id})")
            except Exception as e:
                debug(f"向 UI 发送 TimerCancelled 消息失败: {e}", "warning")

            debug(f"定时器已成功中途取消: id={timer_id}")
            return True

    def list_active_timers(self) -> list[dict]:
        """返回所有当前活跃定时器的详细信息（剩余时间等）"""
        with self._manager_lock:
            active = []
            now = time.time()
            for tid, info in self._timers.items():
                elapsed = now - info["started_at"]
                remaining = max(0.0, info["delay_seconds"] - elapsed)
                active.append({
                    "timer_id": tid,
                    "session_id": info["session_id"],
                    "delay_seconds": info["delay_seconds"],
                    "remaining": round(remaining, 1),
                    "started_at": info["started_at"],
                    "prompt": info["prompt"]
                })
            return sorted(active, key=lambda x: x["remaining"])


timer_manager = TimerManager()


def create_timer(delay_seconds: float, prompt: str, pipe_conn=None) -> str:
    """工具函数：为当前活动会话设置一个一次性定时器，并在到期后唤醒。"""
    try:
        from SessionManage.SessionControl import globalsessionid
        # 获取当前会话 ID
        session_id = globalsessionid
        if not session_id:
            from UACom.UA_communication import _default
            session_id = getattr(_default, "agent_id", "") or "default_session"

        if not session_id:
            return "Error: 未找到当前活动会话ID，无法设置定时器。"

        # 获取连接
        if pipe_conn is None:
            from UACom.UA_communication import _default
            if _default is not None:
                pipe_conn = getattr(_default, "conn", None)

        if not pipe_conn:
            return "Error: 定时器工具无法获取 UI 管道连接，无法注册定时器。"

        timer_id = timer_manager.register_timer(
            session_id=str(session_id),
            delay_seconds=float(delay_seconds),
            prompt=str(prompt),
            pipe_conn=pipe_conn
        )
        return (
            f"定时器设置成功！定时器ID为 {timer_id}，将在 {delay_seconds} 秒后触发。\n"
            f"到期后，Agent 会主动向 UI 发送唤醒消息，自动用预设 prompt 追问您：'{prompt}'。\n"
            f"现在，您可以给出最终回复并安全结束当前的 Loop 任务循环（AI 回复后本轮工作即告一段落），静候定时器将其唤醒。"
        )
    except Exception as e:
        debug(f"执行 create_timer 工具出错: {e}", "error")
        return f"设置定时器失败，发生内部错误: {e}"