from openai import OpenAI
import json
from datetime import datetime
from Skill.SkillsManager.SkillScan import GetSkillsPromptText
from LLM.LLM_If import SendMsgToLLMif
from Tools.MainToolCall import main_tool_call
from pathlib import Path
import threading
import uuid
from UACom import AG_UI_protocol as aup
from SessionManage.ContextManager import ContextConfig, ContextManager
from Common.image_message import content_plain_text
from SessionManage.SessionStorage import (
    HISTORY_DIR,
    list_session_metas,
    save_session_meta,
    clear_context_artifacts,
    create_session_storage,
    delete_session_storage,
    load_context_state,
    load_history,
    migrate_history_tree,
    migrate_index_to_meta,
    reset_session_token_usage,
    save_history,
    session_history_path,
)
from Common.debug_log import debug
from Common.paths import get_user_cwd

Is_CreatedNewSessionState = False  # 用于标记是否创建了新会话
globalsessionid = None  # 用于存储全局会话ID
globalsession_header_info = []  # 用于存储会话头文件信息
_history_migration_checked = False
_context_manager = ContextManager()
def Is_CreatedNewSession():
    global Is_CreatedNewSessionState
    global globalsession_header_info
    return Is_CreatedNewSessionState, globalsession_header_info

def Set_CreatedNewSessionState(session_header_info, value: bool = True):
    global Is_CreatedNewSessionState
    global globalsession_header_info
    globalsession_header_info = session_header_info
    Is_CreatedNewSessionState = value   

def Read_session_header_file(pipe_conn=None):
    global _history_migration_checked
    if not _history_migration_checked:
        migrate_history_tree()
        _history_migration_checked = True
    # 改为扫描每会话 meta.json，不再读全局 sessions.json（多开无锁隔离）。
    return list_session_metas()


def Write_session_header_file(session_info, pipe_conn=None):
    """把会话列表写回。改为逐会话写各自 meta.json，多实例各写各的、互不覆盖。

    空列表等价无操作。删除场景下被删目录已 rmtree，重写 remaining 的 meta 无副作用。
    """
    if not isinstance(session_info, list):
        return
    for entry in session_info:
        if not isinstance(entry, dict):
            continue
        session_id = str(entry.get("session_id") or "").strip()
        if not session_id:
            continue
        save_session_meta(session_id, entry)

def _build_tool_calls_payload(tools):
    """
    构造供 LLM 历史记录使用的 tool_calls 载荷格式。
    因为 OpenAI 等接口要求在 history 中记录 assistant 发出的 tool_calls 时，
    需要遵循特定的 JSON 结构 (包含 id, type, function.name, function.arguments)。
    此函数将对象形式或字典形式的工具调用列表转换为标准字典列表。
    """
    payload = []
    for tool_call in tools or []:
        if hasattr(tool_call, "id") and hasattr(tool_call, "function"):
            payload.append(
                {
                    "id": tool_call.id,
                    "type": getattr(tool_call, "type", "function"),
                    "function": {
                        "name": tool_call.function.name,
                        "arguments": tool_call.function.arguments,
                    },
                }
            )
        elif isinstance(tool_call, dict):
            payload.append(tool_call)
    return payload


def _sanitize_tool_calls_payload(payload):
    """写历史前清洗 tool_calls 载荷，杜绝非法 arguments 污染会话历史。

    模型偶尔因输出被截断（max_tokens 上限等）吐出未闭合的 arguments 字符串，
    这种坏数据一旦写进历史，下一轮发给上游就触发 400 InvalidParameter，
    且上游不指明具体字段，会拖死整个会话。

    对 arguments 不是合法 JSON 的条目：
      - 把 arguments 兜底成 "{}"（合法空对象），保证历史绝无坏 JSON；
      - 返回该 tool_call_id 集合，调用方据此跳过真实执行，直接回填
        "参数被截断，请重新生成完整参数" 的错误结果给 LLM，让其重试。

    Returns:
        (cleaned_payload, broken_ids) -- 清洗后的载荷 + 需兜底的 id 集合。
    """
    cleaned = []
    broken_ids = set()
    for call in payload or []:
        if not isinstance(call, dict):
            cleaned.append(call)
            continue
        function = call.get("function") or {}
        arguments = function.get("arguments")
        # 非字符串（None / dict）按"合法"放行，交给下游工具参数校验处理。
        valid = True
        if isinstance(arguments, str):
            try:
                json.loads(arguments)
            except (json.JSONDecodeError, ValueError):
                valid = False
        if valid:
            cleaned.append(call)
        else:
            call_id = call.get("id") or ""
            broken_ids.add(call_id)
            # 复制一份再改，避免改动模型返回的原始对象。
            safe_call = dict(call)
            safe_function = dict(function)
            safe_function["arguments"] = "{}"
            safe_call["function"] = safe_function
            cleaned.append(safe_call)
            debug(
                f"LegacySession 检测到非法 arguments，已兜底为空对象: "
                f"id={call_id}, name={function.get('name')}",
                "warning",
            )
    return cleaned, broken_ids

def _load_file(path: str, as_json: bool = False, pipe_conn=None):
    """读取文本或 JSON 文件，统一返回错误字符串。"""
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f) if as_json else f.read().strip()
    except FileNotFoundError:
        msg = f"Error in SessionControl: {path} 文件不存在"
        debug(msg, "error")
        return msg
    except UnicodeDecodeError:
        msg = f"Error in SessionControl: {path} 编码不是 UTF-8"
        debug(msg, "error")
        return msg
    except json.JSONDecodeError as e:
        msg = f"Error in SessionControl: {path} 不是合法 JSON: {e}"
        debug(msg, "error")
        return msg
    except OSError as e:
        msg = f"Error in SessionControl: 读取 {path} 失败: {e}"
        debug(msg, "error")
        return msg
# 当前选中的系统提示词文件名（None 表示用默认 system_prompt.md）。
# 由 /role 命令设置，无活动会话时只记下不报错，下次创建会话时生效；
# 有活动会话时同时立即替换当前会话的 system 消息。
_current_role_file: str | None = None


def set_current_role(role_file: str | None) -> str:
    """设置当前系统提示词文件名，返回规范化后的文件名。

    role_file 为空/None 时清除自定义，回退默认 system_prompt.md。
    只取 Path.name 防路径穿越。
    """
    global _current_role_file
    if role_file:
        _current_role_file = Path(str(role_file)).name or None
    else:
        _current_role_file = None
    return _current_role_file or "system_prompt.md"


def get_current_role() -> str:
    """返回当前选中的提示词文件名（未自定义时为默认 system_prompt.md）。"""
    return _current_role_file or "system_prompt.md"


def get_system_prompt(role_file: str | None = None):
    """读取系统提示词，统一返回错误字符串。

    role_file 为空/None 时用当前选中的角色文件（_current_role_file），
    仍为空则读默认文件 ./System/system_prompt.md；
    指定文件名时只取 Path.name（防止路径穿越），限定在 System 目录内。
    读不到时回退默认文件并 debug 警告，保证调用方始终拿到可用字符串。
    """
    default_path = "./System/system_prompt.md"
    # 无显式参数时回落到当前选中角色，再回落到默认文件。
    effective_file = role_file or _current_role_file
    target_path = default_path
    if effective_file:
        # 只取文件名，禁止 ../ 或绝对路径逃出 System 目录。
        safe_name = Path(str(effective_file)).name
        if safe_name and safe_name not in {".", ".."}:
            target_path = str(Path("./System") / safe_name)
    system_prompt = _load_file(target_path)
    if not isinstance(system_prompt, str):
        return str(system_prompt)
    # 目标文件读失败（返回的错误字符串以 "Error in SessionControl" 开头）时回退默认文件。
    if effective_file and isinstance(system_prompt, str) and system_prompt.startswith("Error in SessionControl"):
        debug(f"读取提示词文件失败，回退默认: {target_path}", "warning")
        fallback = _load_file(default_path)
        return fallback if isinstance(fallback, str) else str(fallback)
    return system_prompt


def _build_system_prompt_with_skills(role_file: str | None = None) -> str:
    """组装系统提示词 + 无条件追加技能清单。

    复用 get_system_prompt 读 role 文件（含读失败回退默认），再在末尾追加
    GetSkillsPromptText() 返回的技能清单文本（读内存缓存，启动时已扫描）。
    新会话创建（CreateNewSession）与切换角色（ReplaceSystemPrompt）都用它，
    保证 system 消息始终带最新 skills，且切角色后 skills 不丢。
    skills 文本为空（无技能）时只返回原始 system_prompt。
    """
    base = get_system_prompt(role_file)
    if not isinstance(base, str):
        base = str(base)

    from Common.permission_mode import load_permission_mode
    if load_permission_mode() == "ask":
        return base

    skills_text = GetSkillsPromptText()
    if not skills_text:
        return base
    return base + "\n\n" + skills_text

def get_role_tool_payload(tools):
    payload = []
    for tool_call in tools or []:
        if hasattr(tool_call, "id") and hasattr(tool_call, "function"):
            payload.append(
                {
                    "id": tool_call.id,
                    "type": getattr(tool_call, "type", "function"),
                    "function": {
                        "name": tool_call.function.name,
                        "arguments": tool_call.function.arguments,
                    },
                }
            )
        elif isinstance(tool_call, dict):
            payload.append(tool_call)
    return payload


def Session_AI_update_Title(session_id, first_message_str, pipe_conn=None):
    Is_CreatedNewSessionState, session_header_info = Is_CreatedNewSession()
    if Is_CreatedNewSessionState and session_header_info:
            message = [
                {
                    "role": "user",
                    "content": f"请根据以下用户输入内容为会话生成标题 ：<用户输入内容开始>{first_message_str} <用户输入内容结束>。标题要求在20字以内，返回结果只需要标题文本，且是文本格式，不需要其他内容，不能有任何格式控制字符比如换行等",
                }
            ]
            llm_response = SendMsgToLLMif(message)
            if isinstance(llm_response, str):
                try:
                    llm_response = json.loads(llm_response)
                except json.JSONDecodeError:
                    llm_response = {}
            new_title = None
            if isinstance(llm_response, dict):
                content_str = llm_response.get("content")
                err_str = llm_response.get("error")

                # 校验响应中没有携带 error，且 content 不是以 "Error in SendMsgToLLM" 开头的错误信息
                if not err_str and isinstance(content_str, str):
                    content_str = content_str.strip()
                    if content_str and not content_str.startswith("Error in SendMsgToLLM"):
                        new_title = content_str

            # 若提取失败或存在异常报错，回退到默认标题
            if not new_title:
                new_title = "新的会话"

            token_usage = (
                llm_response.get("tokens") or {}
                if isinstance(llm_response, dict)
                else {}
            )
            for session in session_header_info:
                if session_id == session_header_info[-1]["session_id"]:
                    session_header_info[-1]["title"] = new_title
                    Write_session_header_file(session_header_info, pipe_conn=pipe_conn)
                    debug(f"会话标题已更新为: {new_title}")
                    break
            Set_CreatedNewSessionState(session_header_info, False)
            return token_usage
    else:
        return {}


    
def CreateNewSession(pipe_conn=None):
    ####################
    # 更新全局会话头文件信息
    session_header_info = Read_session_header_file(pipe_conn)
    # session_id 带三位毫秒后缀，把多开同秒建会话的撞名概率降到可忽略。
    # 一次 now() 取值，避免分两次取跨秒导致前后缀不一致。
    now = datetime.now()
    session_id = now.strftime("%Y%m%d_%H%M%S_") + now.strftime("%f")[:3]
    created_at = now.strftime("%Y-%m-%d %H:%M:%S")
    if session_header_info: #sesssion_header不为空，说明有历史会话
        session_header_info.append(
            {
                "session_id": session_id,
                "title": "新的会话",
                "created_at": created_at,
                "file": session_history_path(session_id).as_posix(),
            }
        )

    else: #sesssion_header为空，说明没有历史会话
        session_header_info = [
            {
                "session_id": session_id,
                "title": "新的会话",
                "created_at": created_at,
                "file": session_history_path(session_id).as_posix(),
            }
        ]
    # Write_session_header_file(session_header_info)
    Set_CreatedNewSessionState(session_header_info, True)
    # 创建新的当前会话信息：system 消息无条件追加技能清单（新会话取一次内存缓存）。
    system_prompt = _build_system_prompt_with_skills()
    history = [
        {
            "role": "system",
            "content": system_prompt,
        }
    ]
    path = session_history_path(session_id)
    try:
        create_session_storage(session_id, history)
        Write_session_header_file(session_header_info, pipe_conn)
        msg = f"新会话已创建: {path}"
        debug(msg)
        return msg, session_id
    except FileExistsError:
        msg = f"会话已存在: {path}"
        debug(msg, "warning")
        return msg, None
    except OSError as e:
        msg = f"Error in CreateSession: 创建 {path} 失败: {e}"
        debug(msg, "error")
        return msg, None


def _session_history_path(session_id: str) -> Path:
    return session_history_path(session_id)


def _delete_session_history_file(session_entry: dict, pipe_conn=None) -> bool:
    return delete_session_storage(session_entry["session_id"])


def _find_session_by_id(session_header_info: list, session_id: str):
    for session in session_header_info:
        if session.get("session_id") == session_id:
            return session
    return None


def DeleteSession(session_id=None, pipe_conn=None):
    """
    删除指定会话或全部会话。

    session_id 支持:
      - 具体会话 ID，如 20260711_180034
      - 列表序号（1-based，与 /selectsession 一致）
      - "all" / "*" 删除全部会话
    """
    if session_id is None or not str(session_id).strip():
        msg = "Error in DeleteSession: 请指定会话ID、序号，或使用 all 删除全部"
        debug(msg, "error")
        return msg, False

    session_id = str(session_id).strip()
    session_header_info = Read_session_header_file(pipe_conn)
    if not session_header_info:
        msg = "没有可删除的会话"
        debug(msg, "warning")
        return msg, False

    if session_id.lower() in ("all", "*"):
        deleted_ids = []
        for session in session_header_info:
            if _delete_session_history_file(session, pipe_conn):
                deleted_ids.append(session["session_id"])
        Write_session_header_file([], pipe_conn)
        Set_CreatedNewSessionState([], False)
        msg = f"已删除全部会话，共 {len(deleted_ids)} 个"
        debug(msg)
        return msg, True

    target = None
    if session_id.isdigit():
        index = int(session_id) - 1
        if 0 <= index < len(session_header_info):
            target = session_header_info[index]
    else:
        target = _find_session_by_id(session_header_info, session_id)

    if target is None:
        msg = f"未找到会话: {session_id}"
        debug(msg, "warning")
        return msg, False

    if not _delete_session_history_file(target, pipe_conn):
        msg = f"删除会话文件失败: {target['session_id']}"
        debug(msg, "error")
        return msg, False

    remaining = [
        session
        for session in session_header_info
        if session.get("session_id") != target["session_id"]
    ]
    Write_session_header_file(remaining, pipe_conn)
    Set_CreatedNewSessionState(remaining, False)
    title = target.get("title") or "未命名会话"
    msg = f"已删除会话: {target['session_id']} ({title})"
    debug(msg)
    return msg, True


def DeleteSessions(session_ids=None, pipe_conn=None):
    """批量删除多个会话（多选删除场景）。

    session_ids 为会话 ID 列表（UI 侧多选器已解析为 id）。逐个删除会话存储，
    最后一次写回剩余索引，避免每删一个就写一次文件。返回 (汇总消息, 是否全部成功)：
    全部删除成功 ok=True；有任何失败 ok=False（消息含失败明细）。
    复用 _delete_session_history_file / Read/Write_session_header_file，不重复造轮子。
    """
    ids = [str(sid).strip() for sid in (session_ids or []) if str(sid).strip()]
    if not ids:
        msg = "Error in DeleteSessions: 请指定至少一个会话 ID"
        debug(msg, "error")
        return msg, False

    session_header_info = Read_session_header_file(pipe_conn)
    # 按 id 建索引，便于逐个查找与统一写回剩余列表。
    id_to_entry = {
        str(entry.get("session_id") or ""): entry for entry in session_header_info
    }

    deleted_ids = []
    failed = []
    for sid in ids:
        entry = id_to_entry.get(sid)
        if entry is None:
            failed.append(f"{sid}(不存在)")
            continue
        if _delete_session_history_file(entry, pipe_conn):
            deleted_ids.append(sid)
            # 从索引中移除，最后一次 Write_session_header_file 统一写回。
            id_to_entry.pop(sid, None)
        else:
            failed.append(f"{sid}(删除文件失败)")

    # 一次性写回剩余会话索引（按原顺序保留未被删除的）。
    remaining = [
        entry
        for entry in session_header_info
        if str(entry.get("session_id") or "") in id_to_entry
    ]
    Write_session_header_file(remaining, pipe_conn)
    Set_CreatedNewSessionState(remaining, False)

    if failed:
        msg = f"已删除 {len(deleted_ids)} 个会话，失败 {len(failed)} 个: {', '.join(failed)}"
        debug(msg, "warning")
        return msg, False
    msg = f"已批量删除 {len(deleted_ids)} 个会话"
    debug(msg)
    return msg, True


def GetSessionList():
    session_header = Read_session_header_file()
    session_list = []
    if session_header:
        for num, session in enumerate(session_header, start=1):
            session_list.append(session)
        if(session_list):
            return session_list,"success",""
        else:
            return session_list,"error","没有可展示的会话"
    else:
        return session_list,"error","没有可展示的会话"
    return session_list,"error","没有可展示的会话"



def save_session(session_id,history):
    save_history(session_id, history)

def load_session(session_id, pipe_conn=None):
    history = load_history(session_id)
    if history is None:
        debug(f"会话不存在或读取失败: {session_history_path(session_id)}", "warning")
    return history

def _normalize_history_messages(lastAIresponse):
    """
    将历史消息统一转换为 messages 列表格式。
    支持 str/dict/list[dict]，其余类型返回错误。
    """
    if not lastAIresponse:
        return [], None

    if isinstance(lastAIresponse, str):
        # 纯字符串按 assistant 的单条回复处理。
        return [{"role": "assistant", "content": lastAIresponse}], None

    if isinstance(lastAIresponse, dict):
        # 调用方已传入标准 message 对象。
        return [lastAIresponse], None

    if isinstance(lastAIresponse, list):
        if all(isinstance(item, dict) for item in lastAIresponse):
            return lastAIresponse, None
        return [], "Error in SendMsgToLLM: lastAIresponse 列表元素必须是字典"

    return [], "Error in SendMsgToLLM: lastAIresponse 仅支持 str/dict/list"

class _ExitSession(Exception):
    """用户请求退出会话（UI 发来 ExitRequest）时抛出，由 StartSession 主循环外层捕获后正常 return。"""
    pass


class _SessionDeleted(Exception):
    """当前活动会话被批量删除时抛出，由 StartSession 捕获后直接 return 回空闲态。

    与 _ExitSession 的区别：不退出 Agent 进程，也不发 End 状态--
    删除分支已发 ResponseMessage(session_cleared=True) 通知 UI 清掉活动会话，
    这里再发 End 会造成消息滞留、吞掉下一轮用户输入。
    """
    pass

def _get_session_name(session_id: str, pipe_conn=None) -> str:
    """从会话索引中查找标题，找不到则回退为 session_id。"""
    for session in Read_session_header_file(pipe_conn):
        if session.get("session_id") == session_id:
            return session.get("title") or "未命名会话"
    return session_id


def _send_session_status(
    pipe_conn,
    session_id: str,
    status: str,
    session_message: str = "",
) -> None:
    """向 UI 发送 Agent 会话状态（Start / Running / End）。"""
    if not pipe_conn:
        return
    session_name = _get_session_name(session_id, pipe_conn)
    pipe_conn.send(
        aup.AgentSessionStatus(
            message=status,
            session_id=session_id,
            session_name=session_name,
            session_status=status,
            session_message=session_message,
        )
    )


def _send_short(pipe_conn, text):
    """
    通过管道向 UI 发送一条短文本提示。
    统一用 TextMessageContentShort 协议对象，避免直接 send 裸字符串导致
    UI 端访问 msg.type 时 AttributeError（str 无 type 属性）。
    """
    if not text:
        return
    pipe_conn.send(aup.TextMessageContentShort(message=str(text)))

def _recv_user_input(pipe_conn):
    """
    从管道阻塞接收一条 UI 消息，按消息类型分流，返回用户的输入文本（str）。
    - UserMessage：返回 message 字段（普通用户输入）。
    - SelectSession：返回 Session_id 字段（防御性处理，StartSession 阶段正常不会收到）。
    - UserCommand：拼成 "/<command> <args>" 文本返回，交给上层当普通输入处理。
    - ExitRequest：抛 _ExitSession 异常，通知 StartSession 退出。
    - 其它未知类型：返回空串，触发上层重新提示输入。
    """
    return _message_to_user_input(pipe_conn.recv())


def _prompt_as_text(prompt) -> str:
    """从 str / 多模态 dict 提示中取出纯文本（命令判断、技能触发等）。"""
    if isinstance(prompt, dict):
        return str(prompt.get("text") or prompt.get("message") or "")
    return str(prompt or "")


def _is_empty_user_prompt(prompt) -> bool:
    """空字符串、或无文本且无图片的 dict，视为结束会话。"""
    if prompt is None:
        return False
    if isinstance(prompt, dict):
        text = str(prompt.get("text") or prompt.get("message") or "").strip()
        images = [item for item in (prompt.get("images") or []) if item]
        return not text and not images
    return prompt == ""


def _message_to_user_input(msg):
    """把已接收的 UI 协议消息转换为会话输入。

    UserMessage 若带 images，返回 ``{"text": ..., "images": [...]}``，
    否则返回纯字符串，保持与旧调用兼容。
    """
    msg_type = getattr(msg, "type", None)
    if msg_type == "U2A_EXIT":
        raise _ExitSession()
    if msg_type == "U2A_USER_MESSAGE":
        text = getattr(msg, "message", "") or ""
        images = [
            str(path)
            for path in (getattr(msg, "images", None) or [])
            if path
        ]
        if images:
            return {"text": text, "images": images}
        return text
    if msg_type == "U2A_SELECT_SESSION":
        return msg.session_id
    if msg_type == "U2A_CLEAR_SESSION":
        return "/clear"
    if msg_type == "U2A_COMPACT_SESSION":
        return "/compact"
    if msg_type == "U2A_UNDO_FILES":
        mode = str(getattr(msg, "mode", "run") or "run").strip().lower()
        if mode in {"", "run"}:
            return "/undo run"
        return f"/undo {mode}"
    if msg_type == "U2A_USER_COMMAND":
        return f"{msg.command} {msg.args}".strip()
    # 兜底：未知消息类型，返回空串让上层重新提示
    return ""


def UndoSessionFiles(session_id, mode: str = "run") -> tuple[str, bool]:
    """回退会话内文件改动。mode: run | step | list"""
    from SessionManage.FileCheckpoint import (
        format_checkpoint_list,
        undo_last_run,
        undo_last_step,
    )

    if not session_id:
        return "没有可回退的会话", False
    normalized = (mode or "run").strip().lower()
    if normalized in {"", "run"}:
        return undo_last_run(session_id)
    if normalized in {"step", "one", "1"}:
        return undo_last_step(session_id)
    if normalized in {"list", "ls", "show"}:
        return format_checkpoint_list(session_id), True
    return (
        "用法: /undo 或 /undo run（整轮）；/undo step（一步）；/undo list（列表）",
        False,
    )


def _handle_in_session_command(session_id, pipe_conn, prompt: str) -> bool:
    """处理会话内斜杠命令。返回 True 表示已处理，不应启动 LoopTask。"""
    text = _prompt_as_text(prompt)
    if not text or not text.startswith("/"):
        return False
    command, _, args = text.partition(" ")
    command = command.strip().lower()
    args = args.strip()

    if command == "/mcp":
        from MCP.MCPClientManager import mcp_manager
        parts = args.split(None, 1)
        sub_cmd = parts[0].lower() if parts else ""
        target = parts[1] if len(parts) > 1 else ""

        if not sub_cmd:
            servers = mcp_manager.get_status()
            if pipe_conn:
                pipe_conn.send(aup.McpStatusResponse(servers=servers))
            return True

        if sub_cmd == "tools" and target:
            tools_text = mcp_manager.get_server_tools_text(target)
            if pipe_conn:
                pipe_conn.send(aup.McpToolsResponse(server_name=target, tools_text=tools_text))
            return True

        elif sub_cmd == "disconnect" and target:
            ok = mcp_manager.disconnect_server(target)
            msg_text = f"成功断开 MCP 服务器 '{target}' 的连接。" if ok else f"断开 MCP 服务器 '{target}' 失败。"
            if pipe_conn:
                pipe_conn.send(aup.ResponseMessage(Status="success" if ok else "error", message=msg_text))
            return True

        elif sub_cmd == "reconnect" and target:
            ok = mcp_manager.reconnect_server(target)
            msg_text = f"成功重连 MCP 服务器 '{target}'。" if ok else f"重连 MCP 服务器 '{target}' 失败。"
            if pipe_conn:
                pipe_conn.send(aup.ResponseMessage(Status="success" if ok else "error", message=msg_text))
            return True

        elif sub_cmd == "remove" and target:
            ok = mcp_manager.remove_server(target)
            msg_text = f"成功从配置中删除 MCP 服务器 '{target}'。" if ok else f"删除 MCP 服务器 '{target}' 失败。"
            if pipe_conn:
                pipe_conn.send(aup.ResponseMessage(Status="success" if ok else "error", message=msg_text))
            return True

    if command == "/clear" and not args:
        message, ok = ClearSessionHistory(session_id, pipe_conn)
        if pipe_conn:
            pipe_conn.send(
                aup.ResponseMessage(
                    Status="success" if ok else "error",
                    message=message,
                )
            )
        return True
    if command == "/compact" and not args:
        message, ok = CompactSession(session_id, pipe_conn)
        if pipe_conn:
            pipe_conn.send(
                aup.ResponseMessage(
                    Status="success" if ok else "error",
                    message=message,
                )
            )
        return True
    if command == "/undo":
        message, ok = UndoSessionFiles(session_id, args or "run")
        if pipe_conn:
            pipe_conn.send(
                aup.ResponseMessage(
                    Status="success" if ok else "error",
                    message=message,
                )
            )
        return True
    if command == "/role":
        # args 为空时回退默认提示词文件（system_prompt.md）。
        message, ok = ReplaceSystemPrompt(session_id, args or None, pipe_conn)
        if pipe_conn:
            pipe_conn.send(
                aup.ResponseMessage(
                    Status="success" if ok else "error",
                    message=message,
                    # 回传当前 role，供 UI 底部状态栏立即刷新显示。
                    metadata={"role": get_current_role()},
                )
            )
        return True
    return False


def _recv_session_prompt(pipe_conn, session_id: str):
    """等待下一条用户输入或会话管理命令。

    返回:
      - str | dict: 用户提示词（可启动 LoopTask；带图时为 dict）
      - None: 会话管理命令已就地处理，继续等待下一条
    """
    while True:
        msg = pipe_conn.recv()
        msg_type = getattr(msg, "type", None)
        if msg_type == "U2A_EXIT":
            raise _ExitSession()
        if msg_type == "U2A_USER_MESSAGE":
            return _message_to_user_input(msg)
        if msg_type in {"U2A_CLEAR_SESSION", "U2A_COMPACT_SESSION", "U2A_UNDO_FILES"}:
            prompt = _message_to_user_input(msg)
            if _handle_in_session_command(session_id, pipe_conn, prompt):
                return None
            return prompt
        if msg_type == "U2A_USER_COMMAND":
            prompt = _message_to_user_input(msg)
            if _handle_in_session_command(session_id, pipe_conn, prompt):
                return None
            return prompt
        if msg_type == "U2A_GET_SESSION_LIST":
            session_list, status, message = GetSessionList()
            pipe_conn.send(
                aup.SessionListResponse(
                    sessions=session_list,
                    status=status,
                    message=message,
                    eventid=getattr(msg, "eventid", None),
                )
            )
            return None
        if msg_type == "U2A_DELETE_SESSION":
            result, status = DeleteSession(getattr(msg, "session_id", None), pipe_conn)
            pipe_conn.send(
                aup.ResponseMessage(
                    Status="success" if status else "error",
                    message=result or "",
                    eventid=getattr(msg, "eventid", None),
                )
            )
            return None
        if msg_type == "U2A_CREATE_NEW_SESSION":
            result, new_session_id = CreateNewSession(pipe_conn)
            pipe_conn.send(
                aup.ResponseMessage(
                    Status="success" if new_session_id else "error",
                    message=result if new_session_id else (result or "创建新会话失败"),
                    eventid=getattr(msg, "eventid", None),
                )
            )
            # 新会话创建后，当前会话继续等待；用户可用 /selectsession 切换。
            return None
        if msg_type == "U2A_SELECT_SESSION":
            # 切换会话：结束当前 StartSession，由调用方重新进入目标会话。
            target = str(getattr(msg, "session_id", "") or "").strip()
            if target.isdigit():
                session_list, status, _ = GetSessionList()
                index = int(target) - 1
                if status == "success" and 0 <= index < len(session_list):
                    target = str(session_list[index].get("session_id") or "")
            if not target or target == session_id:
                pipe_conn.send(
                    aup.ResponseMessage(
                        Status="success",
                        message=f"已在会话 {session_id}",
                        eventid=getattr(msg, "eventid", None),
                    )
                )
                return None
            raise _SwitchSession(target)

        if msg_type == "U2A_CANCEL_TIMER":
            # 活动会话中也支持接收 U2A_CANCEL_TIMER，保证任何时候取消定时器动作一致
            timer_id = getattr(msg, "timer_id", "")
            if timer_id:
                from Tools.create_timer import timer_manager
                ok = timer_manager.cancel_timer(timer_id)
                pipe_conn.send(
                    aup.ResponseMessage(
                        Status="success" if ok else "error",
                        message=f"定时器 {timer_id[:8]}... 取消成功。" if ok else f"未找到定时器 {timer_id[:8]}... 或已过期。",
                        eventid=getattr(msg, "eventid", None),
                    )
                )
            return None

        if msg_type == "U2A_DELETE_SESSIONS":
            # 批量删除：与单个删除同理，活动会话等待输入时就地处理并回响应，
            # 否则消息会被忽略、UI 收不到 ResponseMessage 而卡死。
            requested_ids = [
                str(sid).strip()
                for sid in (getattr(msg, "session_ids", None) or [])
                if str(sid).strip()
            ]
            result, status = DeleteSessions(requested_ids, pipe_conn)
            # 若删除列表含当前活动会话，删除后当前会话已不存在，需退出会话
            # 回到空闲态。ResponseMessage 带 session_cleared 标记通知 UI 清掉
            # 活动会话显示；随后抛 _SessionDeleted 让 StartSession 直接 return
            # 回空闲循环--不再发 End 状态，避免 End 滞留吞掉下一轮用户输入。
            cleared_current = session_id in requested_ids
            pipe_conn.send(
                aup.ResponseMessage(
                    Status="success" if status else "error",
                    message=result or "",
                    eventid=getattr(msg, "eventid", None),
                    metadata={"session_cleared": cleared_current},
                )
            )
            if cleared_current:
                raise _SessionDeleted()
            return None
        debug(f"Session 等待输入时忽略消息: type={msg_type}", "warning")
        return None


class _SwitchSession(Exception):
    """请求切换到另一个会话。"""

    def __init__(self, session_id: str):
        super().__init__(session_id)
        self.session_id = session_id


def _LegacyStartSession(session_id, pipe_conn, initial_prompt: str | None = None):
    """
    启动并管理一个对话会话的核心主循环。
    处理历史记录的加载、用户输入的获取、技能触发判定、与 LLM 接口的交互以及工具函数的回调执行。
    """
    Retry_count = 0
    current_work_dir = get_user_cwd()
    loaded_history = load_session(session_id, pipe_conn)
    if loaded_history is None:
        _send_short(pipe_conn, f"会话 {session_id} 不存在。")
        _send_session_status(pipe_conn, session_id, "End", f"会话 {session_id} 不存在")
        return None
    else:
        history = loaded_history or []

    session_round = 0
    max_rounds = 50  # 设置最大轮数
    round_num = 1
    Session_consumed_in_tokens = 0
    Session_consumed_out_tokens = 0
    Session_consumed_tokens = 0
    system_prompt = get_system_prompt()
    if not history:
        history.append(
            {
                "role": "system",
                "content": system_prompt,
            }
        )
    debug("\n********************Session Start*************************\n")
    _send_session_status(pipe_conn, session_id, "Start", "会话已开始")
    if initial_prompt is not None:
        prompt = initial_prompt
    else:
        _send_short(pipe_conn, "请输入你的问题:")
        _send_session_status(pipe_conn, session_id, "End", "等待用户输入")
        prompt = _recv_user_input(pipe_conn)
    # #
    # prompt = input("请输入你的问题:")
    history.append(
        {
            "role": "user",
            "content": [
                {
                    "type": "text",
                    "text": f"<system-reminder>\n 当前的工作目录是: {current_work_dir},你对文件的edit、rename、delete操作都需要基于此目录下或者此目录的根目录，涉及该目录外的操作需要额外确认，读文件不受限制。\n</system-reminder>\n\n",
                },
                {
                    "type": "text",
                    "text": prompt,
                }
            ],
        }
    )
    Session_AI_update_Title(session_id, prompt, pipe_conn=pipe_conn)
    tools_config = _load_file("./Tools/Tools.json", as_json=True, pipe_conn=pipe_conn)
    if not isinstance(tools_config, dict):
        debug("Error in SendMsgToLLM: Tools.json 不是合法 JSON", "error")
        _send_session_status(pipe_conn, session_id, "End", "Tools.json 配置错误")
        return str(tools_config), None, None
    tool_definitions = tools_config.get("TOOLS")
    if not isinstance(tool_definitions, list):
        debug("Error in SendMsgToLLM: Tools.json 缺少 TOOLS 列表", "error")
        _send_session_status(pipe_conn, session_id, "End", "Tools.json 缺少 TOOLS 列表")
        return "Error in SendMsgToLLM: Tools.json 缺少 TOOLS 列表", None, None

    # 主循环用 try/except _ExitSession 包裹：UI 发来 ExitRequest（用户 Ctrl+C 退出）时，
    # _recv_user_input 会抛 _ExitSession，这里统一捕获后正常 return，让 Agent 进程优雅退出。
    try:
      while True:
        if round_num > max_rounds:
            # 超过最大轮数：通过管道询问 UI 端用户是否继续（Agent 子进程无交互式 stdin，不能用 input()）
            _send_short(pipe_conn, f"已达到最大轮数 {max_rounds},本次会话消耗token {Session_consumed_tokens/1000}k，是否继续会话？(y/n): ")
            _send_session_status(pipe_conn, session_id, "End", "等待用户确认是否继续")
            ask = _recv_user_input(pipe_conn)
            if ask.lower() == "y":
                max_rounds += 20  # 增加循环最大轮数限制
            else:
                debug(f"超出最大轮数，强制结束会话。{round_num}轮已完成。", "warning")
                _send_session_status(pipe_conn, session_id, "End", "超出最大轮数，会话结束")
                break

        debug(f"触发的技能路径: {skill_list}")
        if skill_list != None:
            prompt = f"{skill_content}\n\n{prompt}"
            history.append(
                {
                    "role": "user",
                    "content": skill_content,
                }
            )
        message, history_error = _normalize_history_messages(history)
        if history_error:
            debug(history_error, "error")
            _send_session_status(pipe_conn, session_id, "End", history_error)
            return
        else:
            
            ########################################################################
            #Send message to AI
            debug(f"\n******** 第 {round_num} 次请求LLM ***********\n")
            _send_session_status(pipe_conn, session_id, "Running", f"第 {round_num} 轮处理中")
            from Common.permission_mode import load_permission_mode
            current_mode = load_permission_mode()
            effective_tools = tool_definitions if current_mode != "ask" else None
            llm_result = SendMsgToLLMif(message, effective_tools)
            if isinstance(llm_result, str):
                try:
                    llm_result = json.loads(llm_result)
                except json.JSONDecodeError:
                    llm_result = {"content": llm_result, "error": "LLM 响应不是合法 JSON"}
            if not isinstance(llm_result, dict):
                llm_result = {"content": None, "error": "LLM 响应格式无效"}
            #AI response
            ########################################################################

            # 错误拦截：上游 HTTP/API 异常（含配置读取失败、输入超预算、网络错误、
            # 4xx/5xx 等）会带 error 字段返回，且 content 常被塞成同一条错误串。
            # 必须在此拦住，否则错误串会被当成 AI 正常回答写进 history 并发给用户，
            # 污染上下文。这里复用 Retry_count 重试，超阈值则结束会话。
            llm_error = llm_result.get("error")
            if llm_error:
                Retry_count += 1
                debug(f"LLM 请求出错（第 {Retry_count} 次）: {llm_error}", "error")
                if Retry_count > 3:
                    debug("LLM 连续 3 次请求出错，强制结束会话。", "error")
                    _send_session_status(pipe_conn, session_id, "End", f"LLM 请求连续失败，会话结束：{llm_error}")
                    break
                _send_short(pipe_conn, f"⚠️ LLM 请求出错，正在重试（{Retry_count}/3）：{llm_error}")
                save_session(session_id, history)
                round_num += 1
                continue

            res = llm_result.get("content")
            tool_calls = llm_result.get("tool_calls") or []
            finish_reason = llm_result.get("finish_reason")
            token_usage = llm_result.get("tokens") or {}
            in_tokens = int(token_usage.get("input_tokens") or 0)
            out_tokens = int(token_usage.get("output_tokens") or 0)
            T_tokens = int(token_usage.get("total_tokens") or 0)
            Session_consumed_in_tokens += in_tokens
            Session_consumed_out_tokens += out_tokens
            Session_consumed_tokens += T_tokens

        if res and not (finish_reason == "tool_calls" and tool_calls):
            debug(f"**********AI回答：**********\n{res}")
            if res == "":
                history.append(
                    {
                        "role": "user",
                        "content": "请重新回答",
                    }
                )
                Retry_count += 1
                if Retry_count > 3:
                    debug("AI连续3次回答为空，强制结束会话。", "error")
                    _send_session_status(pipe_conn, session_id, "End", "AI 连续回答为空，会话结束")
                    break
                save_session(session_id,history)
                debug("AI回答为空，已将用户请求重新加入历史记录，再次尝试。", "warning")
                continue
            else :
                history.append(
                    {
                        "role": "assistant",
                        "content": res,
                    }
                )
                save_session(session_id,history)
                _send_short(pipe_conn, res)
                Retry_count = 0  # 重置重试计数器
        if finish_reason == "tool_calls" and tool_calls:
            if res:
                debug(f"**********AI回答：**********\n{res}")
                _send_short(pipe_conn, res)
                history.append(
                    {
                        "role": "assistant",
                        "content": res,
                    }
                )
                save_session(session_id,history)
            tool_calls_payload = _build_tool_calls_payload(tool_calls)
            # 写历史前清洗：arguments 非法 JSON（多为输出被截断）的条目兜底为 "{}"，
            # 防止坏 JSON 污染历史、下一轮发给上游触发 400 拖死整个会话。
            tool_calls_payload, broken_ids = _sanitize_tool_calls_payload(tool_calls_payload)
            first_function = (
                tool_calls_payload[0].get("function", {})
                if tool_calls_payload
                else {}
            )
            debug(f"触发工具调用: {first_function.get('name', 'unknown')}", "warning")

            # 1. 记录 assistant 要求调用工具的意图到历史
            history.append(
                {
                    "role": "assistant",
                    "content": res or "",
                    "tool_calls": tool_calls_payload,
                }
            )
            save_session(session_id,history)
            # 2. 实际执行工具函数
            result = main_tool_call(tool_calls, pipe_conn)

            # 3. 处理工具返回的结果。保证每个 tool_call 都有且仅有一条对应的 role="tool" 响应。
            # 这是大模型 API (特别是 OpenAI) 的严格限制。
            result_by_call_id = {}
            if isinstance(result, list):
                for item in result:
                    if isinstance(item, dict) and item.get("tool_call_id"):
                        result_by_call_id[item.get("tool_call_id")] = item.get("result")

            # 遍历请求的工具调用，将结果一一拼接到历史中
            for idx, call_item in enumerate(tool_calls_payload):
                call_id = call_item.get("id") or f"call_{idx + 1}"
                call_result = result_by_call_id.get(call_id)

                # arguments 被截断导致非法 JSON 时，跳过 main_tool_call 的结果，
                # 直接回填截断错误，提示模型重新生成完整参数。
                if call_id in broken_ids:
                    call_result = {
                        "error": (
                            "function.arguments 不是合法 JSON，"
                            "疑似输出被截断。请重新生成完整的工具调用参数。"
                        ),
                        "truncated": True,
                    }
                # 如果没找到对应 ID 的结果，做兜底处理
                elif call_result is None:
                    # 如果 result 是纯字符串（旧逻辑单工具返回字符串），直接赋值
                    if not isinstance(result, list):
                         call_result = result
                    else:
                         call_result = {"error": f"missing tool result for {call_id}"}

                history.append(
                    {
                        "role": "tool",
                        "tool_call_id": call_id,
                        "content": json.dumps({"result": call_result}, ensure_ascii=False),
                    }
                )
                save_session(session_id,history)

            # 4. 把执行完工具后的结果再次交还给 LLM，让它做后续分析判断
            prompt = "请根据工具执行结果，判断是否继续处理，如果是执行类工具请务必验证是否执行成功，比如调用edit之后必须调用read回读验证；如果任务完成就直接给最终答复，如果任务到达某一阶段，记得更新todo list。"
            history.append(
                {
                    "role": "user",
                    "content": prompt,
                }
            )
            save_session(session_id,history)
            session_round = 1
            round_num += 1
            debug(f"本次请求消耗token: in={in_tokens}, out={out_tokens}, total={T_tokens}")
            debug(f"本轮会话累计消耗token: "
                f"in={Session_consumed_in_tokens}, "
                f"out={Session_consumed_out_tokens}, "
                f"total={Session_consumed_tokens}",
            )
            continue
        # 分支 D/E 合并：finish_reason=="stop" 或非工具调用兜底场景，两者逻辑完全一致。
        # 用户开新问题，重置轮数计数；空输入则结束会话，否则把新问题加入历史继续。
        elif finish_reason == "stop" or not tool_calls:
            if finish_reason not in ("stop", "tool_calls", None):
                debug(f"⚠️ 注意: LLM 停止原因为异常状态 [{finish_reason}]", "warning")
                _send_short(pipe_conn, f"⚠️ LLM 停止原因为异常状态 [{finish_reason}]，可能会影响结果完整性。")

            round_num = 0
            debug("\n********************Session End*************************\n")
            _send_session_status(pipe_conn, session_id, "End", "本轮处理完成，等待新问题")
            prompt = _recv_user_input(pipe_conn)
            if prompt == "":
                _send_session_status(pipe_conn, session_id, "End", "用户结束会话")
                break
            else:
                round_num += 1
                history.append(
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "text",
                                "text": f"<system-reminder>\n 当前的工作目录是: {current_work_dir},你对文件的edit、rename、delete操作都需要基于此目录下或者此目录的根目录，涉及该目录外的操作需要额外确认，读文件不受限制。\n</system-reminder>\n\n",
                            },
                            {
                                "type": "text",
                                "text": prompt,
                            }
                        ],
                    }
                )
                save_session(session_id,history)
                continue
#######################End loop################################
    except _ExitSession:
        # 用户通过 Ctrl+C 退出：保存当前历史后向上抛出，让 Agent 进程结束
        save_session(session_id, history)
        debug("\n********************Session Exit*************************\n")
        _send_session_status(pipe_conn, session_id, "End", "用户退出会话")
        raise



def _sync_system_prompt_mode(history: list[dict], session_id: str) -> list[dict]:
    """确保会话历史中的第一个 system 提示词与当前权限模式（以及 skills 的追加/移除）同步。"""
    if not history:
        return history
    target_prompt = _build_system_prompt_with_skills(get_current_role())
    changed = False
    for message in history:
        if isinstance(message, dict) and message.get("role") == "system":
            if message.get("content") != target_prompt:
                message["content"] = target_prompt
                changed = True
            break
    if changed:
        debug("由于模式或角色更改，已动态更新会话历史中的系统提示词。")
        save_session(session_id, history)
    return history


def get_active_context(session_id):
    """根据完整原始历史生成模型可用上下文；处理失败时安全返回原始历史副本。"""
    history = load_session(session_id)
    if history is None:
        return None
    try:
        history = _sync_system_prompt_mode(history, session_id)
        return _context_manager.build(session_id, history)
    except Exception as exc:
        debug(f"构建 active context 失败，回退受保护尾部: {exc}", "error")
        return _context_manager.safe_fallback(history)


def ClearSessionHistory(session_id, pipe_conn=None):
    """清空会话对话历史，仅保留 system prompt，并重置上下文与 Token 累计。"""
    if not session_id:
        return "没有可清空的会话", False
    if load_session(session_id, pipe_conn) is None:
        return f"会话 {session_id} 不存在", False
    history = [{"role": "system", "content": get_system_prompt()}]
    try:
        save_session(session_id, history)
        clear_context_artifacts(session_id)
        reset_session_token_usage(session_id)
        # 立即重建最小 active context，避免下次请求读到陈旧缓存。
        get_active_context(session_id)
    except (OSError, TypeError, ValueError) as exc:
        msg = f"清空会话失败: {exc}"
        debug(msg, "error")
        return msg, False
    msg = f"会话已清空: {session_id}"
    debug(msg)
    return msg, True


def ReplaceSystemPrompt(session_id, role_file: str | None = None, pipe_conn=None):
    """切换系统提示词为指定文件。

    无论是否有活动会话，都先记下当前角色（set_current_role），
    使后续新建会话自动沿用该提示词。
    - 有活动会话：再立即替换当前会话 history 的 system 消息，清缓存即时生效。
    - 无活动会话：仅记下，等下一条消息创建会话时生效，返回「已选定」提示。
    返回 (提示消息, 是否成功)。
    """
    # 先记下当前角色，使后续新会话自动沿用。set_current_role 已做路径穿越防御。
    selected_name = set_current_role(role_file)
    # 无活动会话：只记下，等下条消息创建会话时生效。
    if not session_id:
        msg = f"已选定系统提示词: {selected_name}（下次发消息时生效）"
        debug(msg)
        return msg, True
    history = load_session(session_id, pipe_conn)
    if history is None:
        # 会话不存在也算记下成功，只是无法立即替换。
        msg = f"已选定系统提示词: {selected_name}（下次发消息时生效）"
        debug(msg)
        return msg, True
    # 读取目标提示词内容（已含读失败回退默认）并追加技能清单，切角色后 skills 不丢。
    new_prompt = _build_system_prompt_with_skills(role_file)
    if not isinstance(new_prompt, str) or not new_prompt:
        return "读取系统提示词文件失败", False
    # 定位第一条 role=system 消息并替换；找不到则前置插入。
    replaced = False
    for message in history:
        if isinstance(message, dict) and message.get("role") == "system":
            message["content"] = new_prompt
            replaced = True
            break
    if not replaced:
        history.insert(0, {"role": "system", "content": new_prompt})
    try:
        save_session(session_id, history)
        # 清空上下文缓存，避免下次请求读到旧 active context。
        clear_context_artifacts(session_id)
        # 立即重建最小 active context。
        get_active_context(session_id)
    except (OSError, TypeError, ValueError) as exc:
        msg = f"切换系统提示词失败: {exc}"
        debug(msg, "error")
        return msg, False
    msg = f"系统提示词已切换为: {selected_name}"
    debug(msg)
    return msg, True


def CompactSession(session_id, pipe_conn=None):
    """强制压缩当前会话的 active context。"""
    if not session_id:
        return "没有可压缩的会话", False
    history = load_session(session_id, pipe_conn)
    if history is None:
        return f"会话 {session_id} 不存在", False
    clear_context_artifacts(session_id)
    previous = _context_manager.config
    # soft/hard=0 强制进入 strong 压缩模式。
    _context_manager.config = ContextConfig(
        max_tokens=previous.max_tokens,
        soft_ratio=0.0,
        hard_ratio=0.0,
        target_ratio=min(0.45, previous.target_ratio),
        recent_turns=2,
        readback_segments=previous.readback_segments,
        summary_chars=previous.summary_chars,
    )
    try:
        active = _context_manager.build(session_id, history)
        tokens = _context_manager.estimate_tokens(active)
        msg = f"上下文已压缩: 约 {tokens:,} tokens（{len(active)} 条消息）"
        debug(msg)
        return msg, True
    except Exception as exc:
        msg = f"压缩上下文失败: {exc}"
        debug(msg, "error")
        return msg, False
    finally:
        _context_manager.config = previous


def History_append(role, content, session_id, **message_fields):
    """先永久追加完整消息，再返回预算内的 active context。

    ``message_fields`` 用于保留 tool_calls、tool_call_id、name 等消息字段。

    关键不变量：role=tool 的消息必须严格紧跟其对应的 assistant.tool_calls，
    一旦中间漏写（哪怕只是因为会话突然找不到），下游发给上游时就会触发
    "tool call result does not follow tool call" 400，会话整体不可恢复。
    因此本函数在"应该写但写不进去"时必须抛异常，把异常向上传递到
    LoopTask，让主循环明确感知并回滚/终止，而不是静默 return 让历史破洞。
    """
    history = load_session(session_id)
    if history is None:
        # 之前这里 debug + return，会让后续 tool 消息或 assistant 消息丢失，
        # 直接污染历史结构。改为抛异常，调用方必须能感知并处理。
        raise RuntimeError(
            f"History_append 失败: 会话 {session_id} 不存在或加载失败，"
            f"无法写入 role={role} 消息"
        )
    message = {"role": role, "content": content}
    message.update(message_fields)
    history.append(message)
    # save_session 自身失败时（磁盘、并发锁等）也要抛，避免半写状态。
    save_session(session_id, history)
    return get_active_context(session_id)


# 历史回放单条摘要的字符截断上限：超长文本截断加省略号，避免单条巨长刷屏。
_HISTORY_REPLAY_MAX_CHARS = 500


def _replay_history_summary(session_id, history, pipe_conn) -> None:
    """把会话历史摘要回放给 UI，让用户切会话时能回顾之前聊了啥。

    只取 user/assistant 消息的纯文本，剥离 system-reminder 等注入块（时间/
    工作目录/环境等背景信息回显无意义），单条超长截断。组装成 entries 后一条
    SessionHistoryReplay 消息发出。空历史发空列表（UI 显示"无历史消息"）。
    仅在 StartSession 切换会话时调用，不影响会话历史本身。
    """
    entries = []
    for message in history or []:
        if not isinstance(message, dict):
            continue
        role = str(message.get("role") or "")
        if role not in ("user", "assistant"):
            continue
        # content 可能是 str / 多模态 list / dict，统一提取纯文本。
        text = content_plain_text(message.get("content"))
        text = (text or "").strip()
        if not text:
            continue
        # 跳过注入的背景信息块（时间/工作目录/环境/截图提示等 system-reminder）。
        if text.startswith("<system-reminder>"):
            continue
        # 单条超长截断，保留首部 + 省略号。
        if len(text) > _HISTORY_REPLAY_MAX_CHARS:
            text = text[:_HISTORY_REPLAY_MAX_CHARS] + "…"
        entries.append({"role": role, "text": text})
    if pipe_conn:
        # 切换/进入会话时一并上报该会话的上下文 token 用量，供 UI 底部状态栏
        # 立即显示当前上下文长度（而非等到首轮 RunFinished 才有值）。
        # 已用量读 context_state.json 的 active_tokens（该会话真实累计）；
        # 上限用当前选中模型的 context_tokens，保证切换会话后立即显示正确模型上限，
        # 而非旧 context_state 里可能过期的 max_tokens。
        from LLM.LLM_Com import get_current_context_limit
        context_state = load_context_state(session_id) or {}
        pipe_conn.send(
            aup.SessionHistoryReplay(
                session_id=session_id,
                entries=entries,
                metadata={
                    "context_tokens": int(
                        context_state.get("active_tokens") or 0
                    ),
                    "context_limit_tokens": get_current_context_limit(),
                    # 当前 role 文件名，供 UI 底部状态栏切会话后立即显示。
                    "role": get_current_role(),
                },
            )
        )


def StartSession(
    session_id,
    pipe_conn,
    initial_prompt: str | None = None,
    *,
    end_condition=None,
    loop_task_factory=None,
    suppress_initial_wait_end: bool = False,
):
    """管理一个会话，并为每条用户请求创建独立的 LoopTask。

    Session 负责历史初始化、等待输入和取消路由；LLM/工具循环由 LoopTask
    负责。``loop_task_factory`` 主要用于测试或替换任务实现。
    """
    history = load_session(session_id, pipe_conn)
    if history is None:
        _send_short(pipe_conn, f"会话 {session_id} 不存在。")
        _send_session_status(pipe_conn, session_id, "End", "会话不存在")
        return None

    if not history:
        history.append({"role": "system", "content": get_system_prompt()})
        save_session(session_id, history)

    # 切换/进入会话时回放历史摘要给 UI，让用户能回顾这会话之前聊了啥。
    # 放在 Start 状态消息之前，使历史先于"会话已开始"渲染。
    _replay_history_summary(session_id, history, pipe_conn)

    if loop_task_factory is None:
        # 延迟导入避免 LoopTask 读取本模块历史函数时形成循环导入。
        from SessionManage.LoopTask import LoopTask
        loop_task_factory = LoopTask

    debug(f"Session 开始: session_id={session_id}")
    _send_session_status(pipe_conn, session_id, "Start", "会话已开始")
    prompt = initial_prompt
    last_result = None
    # 会话切换后 UI 已由上一段 End 释放，避免再发一次 End 造成消息滞留。
    has_run = suppress_initial_wait_end

    try:
        while True:
            if prompt is None:
                # 首次选择历史会话时通知 UI 可以输入。任务完成后已发送 End，
                # 不能再发送一次，否则消息会滞留并吞掉下一轮响应。
                if not has_run:
                    _send_session_status(pipe_conn, session_id, "End", "等待用户输入")
                prompt = _recv_session_prompt(pipe_conn, session_id)
                if prompt is None:
                    # 会话管理命令已就地处理，继续等待下一条输入。
                    continue
            if _is_empty_user_prompt(prompt):
                _send_session_status(pipe_conn, session_id, "End", "用户结束会话")
                return last_result

            if _handle_in_session_command(session_id, pipe_conn, prompt):
                prompt = None
                continue

            task = loop_task_factory(
                session_id,
                pipe_conn,
                prompt,
                end_condition,
            )
            task_result = {}

            def run_loop():
                try:
                    task_result["value"] = task.start()
                except BaseException as exc:
                    task_result["error"] = exc

            loop_thread = threading.Thread(
                target=run_loop,
                name=f"LoopTask-{session_id}",
                daemon=True,
            )
            debug(f"Session 启动 LoopTask: session_id={session_id}")
            _send_session_status(pipe_conn, session_id, "Running", "任务处理中")
            loop_thread.start()

            pending_prompt = None
            exit_requested = False
            while loop_thread.is_alive():
                try:
                    ready = pipe_conn.poll(0.1)
                except KeyboardInterrupt:
                    # Windows 控制台 Ctrl+C 会打到 Agent 进程；转为任务取消，勿直接崩溃。
                    debug(
                        f"Agent 收到控制台中断，取消当前任务: {session_id}",
                        "warning",
                    )
                    task.cancel()
                    continue
                if not ready:
                    continue
                try:
                    message = pipe_conn.recv()
                except KeyboardInterrupt:
                    debug(
                        f"Agent 在接收消息时中断，取消当前任务: {session_id}",
                        "warning",
                    )
                    task.cancel()
                    continue
                message_type = getattr(message, "type", None)
                if message_type == "U2A_CANCEL_LOOP":
                    requested_run_id = getattr(message, "run_id", None)
                    current_run_id = getattr(task, "run_id", None)
                    if not requested_run_id or requested_run_id == current_run_id:
                        debug(f"Session 转发 LoopTask 取消请求: {session_id}", "warning")
                        task.cancel()
                    continue
                if message_type == "U2A_CANCEL_TIMER":
                    timer_id = getattr(message, "timer_id", "")
                    if timer_id:
                        from Tools.create_timer import timer_manager
                        ok = timer_manager.cancel_timer(timer_id)
                        pipe_conn.send(
                            aup.ResponseMessage(
                                Status="success" if ok else "error",
                                message=f"定时器 {timer_id[:8]}... 取消成功。" if ok else f"未找到定时器 {timer_id[:8]}... 或已过期。",
                                eventid=getattr(message, "eventid", None),
                            )
                        )
                    continue

                if message_type == "U2A_EXIT":
                    debug(f"Session 收到退出请求: {session_id}", "warning")
                    task.cancel()
                    exit_requested = True
                    continue
                if message_type == "U2A_QUESTION_RESPONSE":
                    accepted = task.submit_question_response(
                        getattr(message, "tool_call_id", ""),
                        getattr(message, "answers", []),
                    )
                    debug(
                        f"Session 转发用户问题回答: accepted={accepted}, "
                        f"tool_call_id={getattr(message, 'tool_call_id', '')}"
                    )
                    continue
                if message_type in {
                    "U2A_CLEAR_SESSION",
                    "U2A_COMPACT_SESSION",
                    "U2A_UNDO_FILES",
                }:
                    # 任务进行中先取消，结束后再执行清理/压缩/回退。
                    debug(
                        f"Session 缓存会话命令并取消当前任务: {message_type}",
                        "warning",
                    )
                    task.cancel()
                    pending_prompt = _message_to_user_input(message)
                    continue
                if message_type in {
                    "U2A_USER_MESSAGE",
                    "U2A_USER_COMMAND",
                }:
                    # UI 通常会等任务结束再允许输入；这里保留一条提前到达的请求。
                    pending_prompt = _message_to_user_input(message)
                    debug(f"Session 缓存提前到达的用户请求: {session_id}")
                    continue
                debug(
                    f"Session 运行期间忽略消息: type={message_type}",
                    "warning",
                )

            loop_thread.join()
            if "error" in task_result:
                raise task_result["error"]
            last_result = task_result.get("value")
            _send_session_status(pipe_conn, session_id, "End", "本轮任务完成")
            debug(f"Session LoopTask 完成: session_id={session_id}")
            has_run = True

            if exit_requested:
                raise _ExitSession()
            prompt = pending_prompt
    except _SwitchSession as switch:
        debug(
            f"Session 切换: {session_id} -> {switch.session_id}",
            "warning",
        )
        # 核心修复：切换会话时，旧会话不应向 UI 发送 "End" 消息。
        # 否则 UI 收到 "End" 会立即提前退出等待响应的循环（状态变为 WAIT_INPUT），
        # 导致新会话随后发送的 SessionHistoryReplay（历史记录）与 Start（会话开始）消息积压在 Pipe 管道中不被消费。
        # 这里移除对旧会话发送 End 的行为，转而让新会话正常初始化并最终由新会话发送 "End" 释放 UI。
        return StartSession(
            switch.session_id,
            pipe_conn,
            end_condition=end_condition,
            loop_task_factory=loop_task_factory,
            suppress_initial_wait_end=False,
        )
    except _SessionDeleted:
        # 当前会话被批量删除：ResponseMessage 已通知 UI 清活动会话标记，
        # 这里不发 End（避免滞留吞下轮输入），直接 return 回空闲态。
        debug(f"Session 被删除，退出会话回空闲态: session_id={session_id}", "warning")
        return last_result
    except _ExitSession:
        debug(f"Session 退出: session_id={session_id}", "warning")
        _send_session_status(pipe_conn, session_id, "End", "用户退出会话")
        raise