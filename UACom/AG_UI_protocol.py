"""Agent 与 UI 之间的稳定消息协议。

业务消息都继承 :class:`ProtocolMessage`。新增消息类型时只需声明一个
dataclass 并给出唯一的 ``type``，通信层不需要修改。
"""

from __future__ import annotations

import time
import uuid
from dataclasses import asdict, dataclass, field, fields
from typing import Any, ClassVar, Literal, Mapping, TypeVar


PROTOCOL_VERSION = "1.0"
_MESSAGE_REGISTRY: dict[str, type["ProtocolMessage"]] = {}
TMessage = TypeVar("TMessage", bound="ProtocolMessage")


@dataclass(kw_only=True)
class ProtocolMessage:
    """所有协议消息共用的信封字段。

    ``eventid`` 保留旧名称以兼容现有 Agent/UI；``correlation_id`` 用于把
    响应精确关联到请求；``agent_id`` 防止多 Agent 消息串线。
    """

    eventid: str = field(default_factory=lambda: str(uuid.uuid4()))
    agent_id: str = ""
    direction: Literal["A2U", "U2A", ""] = ""
    correlation_id: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    timestamp: float = field(default_factory=time.time)
    protocol_version: str = PROTOCOL_VERSION
    type: ClassVar[str] = "PROTOCOL_MESSAGE"
    is_response: ClassVar[bool] = False

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        message_type = getattr(cls, "type", "")
        if (
            isinstance(message_type, str)
            and message_type
            and message_type != ProtocolMessage.type
        ):
            _MESSAGE_REGISTRY[message_type] = cls

    @property
    def event_id(self) -> str:
        """``eventid`` 的规范化别名。"""
        return self.eventid

    def to_dict(self) -> dict[str, Any]:
        """转换成不依赖 Python pickle 的可序列化字典。"""
        result = asdict(self)
        result["type"] = self.type
        return result

    @classmethod
    def from_dict(cls: type[TMessage], data: Mapping[str, Any]) -> TMessage:
        """从字典恢复消息；未知类型降级为 GenericMessage，便于协议扩展。"""
        raw = dict(data)
        message_type = str(raw.pop("type", ""))
        if "event_id" in raw and "eventid" not in raw:
            raw["eventid"] = raw.pop("event_id")
        target = _MESSAGE_REGISTRY.get(message_type)
        if target is None:
            envelope_keys = {
                "eventid", "agent_id", "direction", "correlation_id", "metadata",
                "timestamp", "protocol_version",
            }
            envelope = {key: raw.pop(key) for key in tuple(raw) if key in envelope_keys}
            return GenericMessage(message_type=message_type, payload=raw, **envelope)  # type: ignore[return-value]
        accepted = {item.name for item in fields(target)}
        extra = {key: raw.pop(key) for key in tuple(raw) if key not in accepted}
        if extra:
            metadata = dict(raw.get("metadata") or {})
            metadata.setdefault("_extra", {}).update(extra)
            raw["metadata"] = metadata
        return target(**raw)  # type: ignore[return-value]

    def make_response(self, response: TMessage) -> TMessage:
        """补齐响应的 Agent 和关联 ID，并返回响应对象。"""
        if not response.agent_id:
            response.agent_id = self.agent_id
        response.correlation_id = self.eventid
        return response


@dataclass
class GenericMessage(ProtocolMessage):
    """接收端尚未认识的新消息类型，不丢失其业务载荷。"""

    message_type: str = "GENERIC"
    payload: dict[str, Any] = field(default_factory=dict)

    @property
    def type(self) -> str:  # type: ignore[override]
        return self.message_type

    def to_dict(self) -> dict[str, Any]:
        result = {
            "eventid": self.eventid,
            "agent_id": self.agent_id,
            "direction": self.direction,
            "correlation_id": self.correlation_id,
            "metadata": self.metadata,
            "timestamp": self.timestamp,
            "protocol_version": self.protocol_version,
            **self.payload,
            "type": self.message_type,
        }
        return result


def message_from_dict(data: Mapping[str, Any]) -> ProtocolMessage:
    return ProtocolMessage.from_dict(data)


# Agent -> UI 方向
@dataclass
class RunStarted(ProtocolMessage):
    run_id: str
    type: ClassVar[str] = "A2U_RUN_STARTED"

@dataclass
class TimerWakeup(ProtocolMessage):
    """定时器到期唤醒消息。"""
    session_id: str
    prompt: str
    timer_id: str
    type: ClassVar[str] = "A2U_TIMER_WAKEUP"

@dataclass
class TimerRegistered(ProtocolMessage):
    """定时器注册成功通知，以便 UI 实时维护本地倒计时"""
    timer_id: str
    session_id: str
    delay_seconds: float
    prompt: str
    started_at: float
    type: ClassVar[str] = "A2U_TIMER_REGISTERED"

@dataclass
class TimerCancelled(ProtocolMessage):
    """定时器被中途取消通知，以便 UI 本地销毁倒计时"""
    timer_id: str
    type: ClassVar[str] = "A2U_TIMER_CANCELLED"

@dataclass
class TextMessageStart(ProtocolMessage):
    message_id: str
    role: str   # "assistant" / "user" / "tool"  / "system"
    type: ClassVar[str] = "A2U_TEXT_MESSAGE_START"

@dataclass
class TextMessageContent(ProtocolMessage):
    message_id: str
    delta: str
    type: ClassVar[str] = "A2U_TEXT_MESSAGE_CONTENT"

@dataclass
class TextMessageContentShort(ProtocolMessage):
    message: str
    type: ClassVar[str] = "A2U_TEXT_MESSAGE_CONTENT_SHORT"

@dataclass
class TextMessageEnd(ProtocolMessage):
    message_id: str
    type: ClassVar[str] = "A2U_TEXT_MESSAGE_END"

@dataclass
class ToolCallStart(ProtocolMessage):
    tool_call_id: str
    tool_call_name: str
    type: ClassVar[str] = "A2U_TOOL_CALL_START"

@dataclass
class ToolCallArgs(ProtocolMessage):
    tool_call_id: str
    delta: str
    type: ClassVar[str] = "A2U_TOOL_CALL_ARGS"

@dataclass
class ToolCallEnd(ProtocolMessage):
    tool_call_id: str
    type: ClassVar[str] = "A2U_TOOL_CALL_END"

@dataclass
class ToolCallResult(ProtocolMessage):
    tool_call_id: str
    content: str
    type: ClassVar[str] = "A2U_TOOL_CALL_RESULT"

@dataclass
class ToolCallProgress(ProtocolMessage):
    """工具执行中的增量输出（如 bash stdout/stderr 行）。"""

    tool_call_id: str
    stream: str  # stdout | stderr | status
    delta: str
    type: ClassVar[str] = "A2U_TOOL_CALL_PROGRESS"

@dataclass
class QuestionRequest(ProtocolMessage):
    tool_call_id: str
    questions: list[dict[str, Any]]
    type: ClassVar[str] = "A2U_QUESTION_REQUEST"

@dataclass
class RunFinished(ProtocolMessage):
    type: ClassVar[str] = "A2U_RUN_FINISHED"


@dataclass
class ContextProgress(ProtocolMessage):
    """任务运行中上报当前上下文 token 用量，供 UI 底部状态栏实时刷新。

    与 RunFinished 的区别：RunFinished 是任务结束信号（带完整汇总），
    ContextProgress 是运行中的轻量增量更新，每轮工具执行后发一次。
    """

    context_tokens: int = 0
    context_limit_tokens: int = 0
    type: ClassVar[str] = "A2U_CONTEXT_PROGRESS"

@dataclass
class RunError(ProtocolMessage):
    message: str
    type: ClassVar[str] = "A2U_RUN_ERROR"

@dataclass
class ModelListResponse(ProtocolMessage):
    request_id: str          # 和请求的id对应
    models: list              # ["claude-sonnet-5", "claude-opus-4-8", ...]
    type: ClassVar[str] = "A2U_MODEL_LIST_RESPONSE"
    is_response: ClassVar[bool] = True

@dataclass
class SessionListResponse(ProtocolMessage):
    sessions: list   # [{"session_id": "...", "title": "..."}, ...]
    status: Literal["success", "error"]
    message: str      # 错误消息
    type: ClassVar[str] = "A2U_SESSION_LIST_RESPONSE"
    is_response: ClassVar[bool] = True

@dataclass
class AgentSessionStatus(ProtocolMessage):
    message: Literal["Start", "Running", "End"]
    session_id: str
    session_name: str
    session_status: Literal["Start", "Running", "End"]
    session_message: str
    type: ClassVar[str] = "A2U_AGENT_SESSION_STATUS"


@dataclass
class SessionHistoryReplay(ProtocolMessage):
    """切换会话后 Agent 主动回放该会话的历史摘要给 UI。

    一条消息承载整个会话的摘要列表（会话通常几十条，文本摘要体量小，无需分条
    流式）。entries 为 [{"role": "user"|"assistant", "text": "..."}] 的纯文本
    摘要，已剥离 system-reminder 等注入块、已截断超长。空历史（新会话）发空列表。
    UI 据此渲染历史，让用户切会话时能回顾之前聊了啥。
    """
    session_id: str
    entries: list            # [{"role","text"}] 摘要条目
    type: ClassVar[str] = "A2U_SESSION_HISTORY_REPLAY"


################################## UI -> Agent 方向########################################
@dataclass
class UserMessage(ProtocolMessage):
    message: str
    images: list[str] = field(default_factory=list)  # 本地图片绝对路径
    type: ClassVar[str] = "U2A_USER_MESSAGE"

@dataclass
class QuestionResponse(ProtocolMessage):
    tool_call_id: str
    answers: list[dict[str, Any]]
    type: ClassVar[str] = "U2A_QUESTION_RESPONSE"

@dataclass
class SetModel(ProtocolMessage):
    model_name: str   # 比如 "claude-sonnet-5" / "claude-opus-4-8"
    type: ClassVar[str] = "U2A_SET_MODEL"

@dataclass
class GetModelList(ProtocolMessage):
    request_id: str          # 用于配对响应
    type: ClassVar[str] = "U2A_GET_MODEL_LIST"


############# session management start ##########
@dataclass
class SelectSession(ProtocolMessage):
    session_id: str          # 用于配对响应
    type: ClassVar[str] = "U2A_SELECT_SESSION"

@dataclass
class GetSessionList(ProtocolMessage):
    session_id: str          # 用于配对响应
    type: ClassVar[str] = "U2A_GET_SESSION_LIST"

@dataclass
class CreateNewSession(ProtocolMessage):
    type: ClassVar[str] = "U2A_CREATE_NEW_SESSION"

@dataclass
class DeleteSession(ProtocolMessage):
    session_id: str          # 用于配对响应
    type: ClassVar[str] = "U2A_DELETE_SESSION"

@dataclass
class DeleteSessions(ProtocolMessage):
    """批量删除多个会话（多选删除场景）。

    session_ids 为要删除的会话 ID 列表（与 /selectsession 序号已解析为 id）。
    Agent 侧逐个删除后回 ResponseMessage 汇总成功/失败。
    """
    session_ids: list        # 要批量删除的会话 ID 列表
    type: ClassVar[str] = "U2A_DELETE_SESSIONS"

@dataclass
class CompactCurrentSession(ProtocolMessage):
    type: ClassVar[str] = "U2A_COMPACT_SESSION"


@dataclass
class ClearCurrentSession(ProtocolMessage):
    """清空当前会话历史（保留会话 ID），重置上下文与 Token 累计。"""

    type: ClassVar[str] = "U2A_CLEAR_SESSION"


@dataclass
class UndoFileChanges(ProtocolMessage):
    """回退文件改动。mode: run | step | list"""

    mode: str = "run"
    type: ClassVar[str] = "U2A_UNDO_FILES"
#############session management end##########



@dataclass
class UserCommand(ProtocolMessage):
    command: str             # 斜杠命令名，如 "/model"、"/exit"
    args: str                # 命令参数（无参时为空串）
    type: ClassVar[str] = "U2A_USER_COMMAND"




@dataclass
class ExitRequest(ProtocolMessage):
    type: ClassVar[str] = "U2A_EXIT"   # UI 退出时通知 Agent 一起退出，避免它卡在 recv() 上


@dataclass
class CancelLoop(ProtocolMessage):
    """取消指定 Agent 当前正在执行的 LoopTask，但保留会话。"""

    run_id: str | None = None
    type: ClassVar[str] = "U2A_CANCEL_LOOP"

@dataclass
class CancelTimerRequest(ProtocolMessage):
    """UI 向 Agent 请求取消某个特定的定时器。"""
    timer_id: str
    type: ClassVar[str] = "U2A_CANCEL_TIMER"


### U2A A2U
@dataclass
class ResponseMessage(ProtocolMessage):
    Status: Literal["success", "error"]
    message: str = ""
    type: ClassVar[str] = "A2U_RESPONSE_MESSAGE"
    is_response: ClassVar[bool] = True


@dataclass
class McpStatusResponse(ProtocolMessage):
    """回传已配置的所有 MCP 服务器的连接状态。"""
    servers: list  # [{"name": "...", "type": "...", "status": "...", "error": "..."}]
    type: ClassVar[str] = "A2U_MCP_STATUS_RESPONSE"
    is_response: ClassVar[bool] = True


@dataclass
class McpToolsResponse(ProtocolMessage):
    """回传特定 MCP 服务器的工具列表。"""
    server_name: str
    tools_text: str  # 格式化好的工具详情文本
    type: ClassVar[str] = "A2U_MCP_TOOLS_RESPONSE"
    is_response: ClassVar[bool] = True

