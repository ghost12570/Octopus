"""单次 Agent 任务的 LLM/工具执行循环。"""

import inspect
import json
import queue
import threading
import uuid

from LLM.LLM_If import LLM_Response_Parser, SendMsgToLLMif
from Common.image_message import (
    build_user_content,
    current_model_supports_vision,
    inject_ephemeral_images,
    normalize_user_prompt,
)
from Common.context_reminders import inject_context_reminders
from SessionManage.SessionControl import (
    History_append,
    Session_AI_update_Title,
    get_active_context,
    get_current_role,
    get_system_prompt,
)
from SessionManage.SessionStorage import (
    add_session_token_usage,
    load_context_state,
    save_tool_result,
)
from Tools.MainToolCall import main_tool_call
from Tools.ToolsManager import Get_Toolslist
from Tools.bash_cmd import run_bash_command_tool
from Tools.screenshot import extract_screenshot_path
from SessionManage.FileCheckpoint import (
    MUTATE_TOOLS,
    OPAQUE_TOOLS,
    clear_checkpoint_context,
    record_opaque_mutation,
    set_checkpoint_context,
)
from Common.permission_mode import load_permission_mode
from UACom import AG_UI_protocol as aup
from UACom.UA_communication import BidirectionalCommunicator, EndpointRole
from Common.debug_log import debug


# 破坏性工具集合：auto 模式下这类工具需弹确认（manual 全弹、super 全不弹）。
# OPAQUE_TOOLS/MUTATE_TOOLS 已含大部分写操作与可执行类工具，额外补：
# - http_request：可能向外部服务发送副作用请求。
# - memory_store：改写跨会话持久记忆。
# ask_user_question 不列入：它本身就在向用户提问，super/auto 不拦截。
DESTRUCTIVE_TOOLS = OPAQUE_TOOLS | MUTATE_TOOLS | {"http_request", "memory_store"}


class LoopTask:
    """执行 LLM、工具调用和外部结束条件检测的单次任务循环。"""

    def __init__(self, session_id, pipe_conn, start_prompt, end_condition):
        self.session_id = session_id
        self.pipe_conn = pipe_conn
        self.start_prompt = start_prompt
        self.end_condition = end_condition
        self.__SystemPrompt = get_system_prompt()
        self.__Loop_end_condition = False
        self.__tool_definitions = Get_Toolslist()
        self.__parser = LLM_Response_Parser()
        self.__cancel_event = threading.Event()
        self.__question_responses: dict[str, queue.Queue] = {}
        self.__question_lock = threading.Lock()
        self.__running = False
        self.__run_id = str(uuid.uuid4())
        # 最近一轮 LLM 真实返回的输入 token（含 system+messages+tools，最准确的当前上下文占用）。
        # 每轮拿到 usage 后更新；首轮请求前或模型不返回 usage 时为 0，回退到 active_tokens 估算。
        # 随每个 LoopTask 实例隔离，run 开头会重置，避免跨任务残留。
        self.__last_real_context_tokens = 0
        # 本任务内已选「允许后续同类」放行的工具名集合；随 LoopTask 实例销毁失效。
        self.__auto_allowed_tools: set[str] = set()
        # 本轮待发送的临时视觉图片路径（截图等用完即弃的图片）。
        # 不写会话历史，仅在本轮请求注入后即清空，避免图片在历史里累积撑爆上下文。
        self.__pending_vision_images: list[str] = []
        # 只发 UI 消息，不启动 Reader，避免与 Session 协调器抢读 Pipe。
        self.__ui_communication = BidirectionalCommunicator(
            pipe_conn,
            EndpointRole.AGENT,
            agent_id=str(session_id),
            auto_start=False,
        )
        if self.__tool_definitions is None:
            debug(
                f"session_id: {self.session_id}，工具列表为空，无法执行循环任务",
                "error",
            )
            raise ValueError("工具列表为空，无法执行循环任务")

    @property
    def is_running(self):
        return self.__running

    @property
    def run_id(self):
        return self.__run_id

    @property
    def is_cancelled(self):
        return self.__cancel_event.is_set()

    def cancel(self):
        """请求取消。正在进行的 LLM/工具等待会被尽快打断，后台请求可能仍收尾。"""
        debug(f"LoopTask 收到取消请求: session_id={self.session_id}", "warning")
        self.__cancel_event.set()

    def __run_interruptible(self, fn, *, label: str = "操作"):
        """在后台线程执行阻塞调用；取消后立刻返回，不再干等。

        Returns:
            (result, cancelled)
        """
        box: dict = {}

        def worker():
            try:
                box["value"] = fn()
            except BaseException as exc:
                box["error"] = exc

        thread = threading.Thread(
            target=worker,
            name=f"LoopTask-{label}-{self.session_id}",
            daemon=True,
        )
        thread.start()
        while thread.is_alive():
            if self.__cancel_event.wait(0.15):
                debug(
                    f"LoopTask 取消等待中的{label}: session_id={self.session_id}",
                    "warning",
                )
                return None, True
        if "error" in box:
            raise box["error"]
        return box.get("value"), False

    def submit_question_response(self, tool_call_id, answers):
        """由 Session 协调器把 UI 的结构化回答交还给等待中的工具调用。"""
        with self.__question_lock:
            response_queue = self.__question_responses.get(str(tool_call_id))
        if response_queue is None:
            debug(f"未找到等待回答的问题: tool_call_id={tool_call_id}", "warning")
            return False
        try:
            response_queue.put_nowait(answers)
            return True
        except queue.Full:
            return False

    def __send_ui(self, protocol_message):
        try:
            self.__ui_communication.send(protocol_message)
        except Exception as exc:
            debug(f"LoopTask 向 UI 发送消息失败: {exc}", "error")

    def __send_text_to_ui(self, text):
        if not text:
            return
        # 当前 UI 以 TextMessageEnd 作为整轮结束信号，因此先使用短消息；
        # 真正的任务结束由 RunFinished / AgentSessionStatus(End) 表示。
        self.__send_ui(aup.TextMessageContentShort(message=str(text)))

    def __send_context_progress(self) -> None:
        """向 UI 推送当前上下文 token 用量（运行中增量更新）。

        每轮工具执行/文本写入后调用：此时历史已 append，ContextManager.build
        已把最新 active_tokens 写进 context_state。读出来推给 UI，让底部
        状态栏在任务运行中实时刷新上下文长度，而非等到 RunFinished 才更新。
        异常兜底 warning，绝不影响主循环。
        """
        try:
            context_state = load_context_state(self.session_id) or {}
            # 延迟导入避免顶层依赖；与 RunFinished / _replay_history_summary 同口径。
            from LLM.LLM_Com import get_current_context_limit
            # 优先用最近一轮真实 prompt_tokens（含 system+messages+tools，最准确）；
            # 首轮请求前或模型不返回 usage 时回退到 active_tokens 估算值（改动5后也含 tools）。
            estimated = int(context_state.get("active_tokens") or 0)
            context_tokens = self.__last_real_context_tokens or estimated
            self.__send_ui(
                aup.ContextProgress(
                    context_tokens=context_tokens,
                    context_limit_tokens=get_current_context_limit(),
                )
            )
        except Exception as exc:
            debug(f"上报上下文进度失败: {exc}", "warning")

    @staticmethod
    def __tool_call_info(tool_call):
        if isinstance(tool_call, dict):
            function = tool_call.get("function") or {}
            return (
                tool_call.get("id") or str(uuid.uuid4()),
                function.get("name") or "unknown",
                function.get("arguments") or "",
            )
        function = getattr(tool_call, "function", None)
        return (
            getattr(tool_call, "id", None) or str(uuid.uuid4()),
            getattr(function, "name", "unknown"),
            getattr(function, "arguments", ""),
        )

    @classmethod
    def __tool_call_payload(cls, tool_call):
        call_id, name, arguments = cls.__tool_call_info(tool_call)
        return {
            "id": call_id,
            "type": (
                tool_call.get("type", "function")
                if isinstance(tool_call, dict)
                else getattr(tool_call, "type", "function")
            ),
            "function": {"name": name, "arguments": arguments},
        }

    @staticmethod
    def __arguments_is_valid(arguments) -> bool:
        """判断 tool_call 的 arguments 是否为合法 JSON。

        模型偶尔会因输出被截断（max_tokens 上限、网络中断等）而吐出未闭合的
        arguments 字符串。这种坏数据一旦写进历史，下一轮发给上游就会触发
        400 InvalidParameter，且上游不指明具体字段，导致整个会话不可用。
        """
        # 非字符串（None / dict）一律按"合法"放行：dict 本就是解析后的形态，
        # None 交给下游工具参数校验处理，不在这里拦截。
        if not isinstance(arguments, str):
            return True
        try:
            json.loads(arguments)
            return True
        except (json.JSONDecodeError, ValueError):
            return False

    @classmethod
    def __sanitize_tool_calls_payload(cls, payload):
        """写历史前清洗 tool_calls 载荷，杜绝非法 arguments 污染会话历史。

        对 arguments 不是合法 JSON 的条目：
          - 把 arguments 兜底成 "{}"（合法空对象），保证历史里绝无坏 JSON；
          - 返回该 tool_call_id，调用方据此跳过真实执行，直接回填一条
            "参数被截断，请重新生成完整参数" 的错误结果给 LLM，让其重试。

        Returns:
            (cleaned_payload, broken_ids) —— 清洗后的载荷 + 需兜底的 id 集合。
        """
        cleaned = []
        broken_ids = set()
        for call in payload:
            if not isinstance(call, dict):
                cleaned.append(call)
                continue
            function = call.get("function") or {}
            arguments = function.get("arguments")
            if cls.__arguments_is_valid(arguments):
                cleaned.append(call)
            else:
                call_id = call.get("id") or str(uuid.uuid4())
                broken_ids.add(call_id)
                # 复制一份再改，避免改动模型返回的原始对象。
                safe_call = dict(call)
                safe_function = dict(function)
                safe_function["arguments"] = "{}"
                safe_call["function"] = safe_function
                cleaned.append(safe_call)
                debug(
                    f"LoopTask 检测到非法 arguments，已兜底为空对象: "
                    f"id={call_id}, name={function.get('name')}",
                    "warning",
                )
        return cleaned, broken_ids

    def __condition_reached(self, context):
        """结束条件支持 condition() 和 condition(context) 两种形式。"""
        if self.end_condition is None:
            return self.__parser.is_stop() and not self.__parser.get_tool_calls()
        if not callable(self.end_condition):
            return bool(self.end_condition)
        try:
            parameter_count = len(inspect.signature(self.end_condition).parameters)
        except (TypeError, ValueError):
            parameter_count = 1
        if parameter_count == 0:
            return bool(self.end_condition())
        return bool(self.end_condition(context))

    def __ask_user_questions(self, tool_call_id, arguments):
        questions = arguments.get("questions") if isinstance(arguments, dict) else None
        if not isinstance(questions, list) or not questions:
            return {"ok": False, "error": "questions 必须是非空列表"}
        response_queue: queue.Queue = queue.Queue(maxsize=1)
        with self.__question_lock:
            self.__question_responses[tool_call_id] = response_queue
        self.__send_ui(
            aup.QuestionRequest(
                tool_call_id=tool_call_id,
                questions=questions,
            )
        )
        try:
            while not self.__cancel_event.is_set():
                try:
                    answers = response_queue.get(timeout=0.2)
                    return {"ok": True, "answers": answers}
                except queue.Empty:
                    continue
            return {"ok": False, "error": "用户取消了问题选择"}
        finally:
            with self.__question_lock:
                self.__question_responses.pop(tool_call_id, None)

    def __summarize_tool_args(self, tool_name, arguments):
        """为权限确认弹窗生成工具参数摘要，便于用户判断风险。"""
        args = arguments if isinstance(arguments, dict) else {}
        if tool_name == "run_bash_command":
            return str(args.get("command") or "")[:200]
        # 写文件类工具一律展示目标路径。
        path = args.get("path") or args.get("file_path") or args.get("input_path")
        if path:
            return str(path)
        # git_ops / process_manage 等以 action 为主。
        action = args.get("action")
        if action:
            return str(action)
        return ""

    def __ask_tool_permission(self, tool_call_id, tool_name, arguments):
        """向 UI 弹出工具执行权限确认框，阻塞等待用户选择。

        复用 QuestionRequest/QuestionResponse 通道，用独立 confirm ID
        避免与 ask_user_question 工具自身的问答混淆。
        返回 "allow_once" | "allow_similar" | "deny"。
        """
        confirm_id = f"confirm:{tool_call_id}"
        summary = self.__summarize_tool_args(tool_name, arguments)
        question_text = f"允许执行工具 {tool_name}？"
        if summary:
            question_text += f"\n参数: {summary}"
        question = {
            "header": "权限确认",
            "question": question_text,
            "multiSelect": False,
            "options": [
                {
                    "label": "允许本次",
                    "description": "仅放行本次调用",
                },
                {
                    "label": "允许本任务后续同类",
                    "description": "本次任务内同名工具不再询问",
                },
                {
                    "label": "拒绝",
                    "description": "不执行该工具，结果回传给 AI",
                },
            ],
        }
        response_queue: queue.Queue = queue.Queue(maxsize=1)
        with self.__question_lock:
            self.__question_responses[confirm_id] = response_queue
        self.__send_ui(
            aup.QuestionRequest(
                tool_call_id=confirm_id,
                questions=[question],
            )
        )
        try:
            while not self.__cancel_event.is_set():
                try:
                    answers = response_queue.get(timeout=0.2)
                except queue.Empty:
                    continue
                # _prompt_questions 把所选选项 label 拼成字符串返回。
                answer_text = ""
                if isinstance(answers, list) and answers:
                    answer_text = str(
                        answers[0].get("answer") if isinstance(answers[0], dict) else ""
                    ).strip()
                if "后续同类" in answer_text or "同类" in answer_text:
                    return "allow_similar"
                if "拒绝" in answer_text or answer_text == "":
                    return "deny"
                return "allow_once"
            # 任务被取消时按拒绝处理，避免静默执行。
            return "deny"
        finally:
            with self.__question_lock:
                self.__question_responses.pop(confirm_id, None)

    def __check_tool_permission(self, tool_call_id, tool_name, arguments):
        """按当前权限模式判定工具是否可执行。

        返回 (allowed, reason)：allowed=False 时 reason 为拒绝原因，
        结果会回传给 LLM。
        """
        # ask_user_question 本身就是向用户提问，任何模式都不拦截它
        # （super/auto 直接执行；manual 也由它自身的提问体现交互）。
        if tool_name == "ask_user_question":
            return True, None
        mode = load_permission_mode()
        # super 模式全部放行。
        if mode == "super":
            return True, None
        # 本次任务已选「允许后续同类」放行的工具直接放行。
        if tool_name in self.__auto_allowed_tools:
            return True, None
        # manual 全部弹确认；auto 仅破坏性工具弹确认。
        need_ask = mode == "manual" or tool_name in DESTRUCTIVE_TOOLS
        if not need_ask:
            return True, None
        decision = self.__ask_tool_permission(tool_call_id, tool_name, arguments)
        if decision == "allow_similar":
            self.__auto_allowed_tools.add(tool_name)
            return True, None
        if decision == "allow_once":
            return True, None
        return False, "用户拒绝执行该工具"

    def __execute_tools(self, tool_calls, history):
        tool_results = []
        tool_calls_payload = [
            self.__tool_call_payload(tool_call) for tool_call in tool_calls
        ]
        # 写历史前清洗：arguments 非法 JSON（多为输出被截断）的条目兜底为 "{}"，
        # 防止坏 JSON 污染历史、下一轮发给上游触发 400 拖死整个会话。
        tool_calls_payload, broken_ids = self.__sanitize_tool_calls_payload(
            tool_calls_payload
        )
        history = History_append(
            role="assistant",
            content=self.__parser.get_content() or "",
            session_id=self.session_id,
            tool_calls=tool_calls_payload,
        )
        if history is None:
            raise RuntimeError("工具调用消息写入会话历史失败")
        for tool_call, payload in zip(tool_calls, tool_calls_payload):
            tool_call_id, tool_name, arguments = self.__tool_call_info(payload)
            debug(
                f"LoopTask 调用工具: name={tool_name}, id={tool_call_id}, "
                f"arguments={arguments}"
            )
            self.__send_ui(
                aup.ToolCallStart(
                    tool_call_id=tool_call_id,
                    tool_call_name=tool_name,
                )
            )
            self.__send_ui(
                aup.ToolCallArgs(
                    tool_call_id=tool_call_id,
                    delta=str(arguments),
                )
            )
            try:
                # arguments 被截断导致非法 JSON 时，不执行真实工具，
                # 直接回填错误结果并提示模型重新生成完整参数。
                if tool_call_id in broken_ids:
                    tool_result = {
                        "error": (
                            "function.arguments 不是合法 JSON，"
                            "疑似输出被截断。请重新生成完整的工具调用参数。"
                        ),
                        "truncated": True,
                    }
                    parsed_arguments = {}
                    debug(
                        f"LoopTask 跳过执行（arguments 非法）: "
                        f"name={tool_name}, id={tool_call_id}",
                        "warning",
                    )
                else:
                    parsed_arguments = arguments
                    if isinstance(arguments, str):
                        try:
                            parsed_arguments = json.loads(arguments)
                        except json.JSONDecodeError:
                            parsed_arguments = {}

                    # 权限网关：manual 全弹 / auto 破坏性弹 / super 全放行。
                    # 拒绝时不执行工具，把拒绝结果作为 tool_result 回传给 LLM，
                    # 任务继续（不中断 LoopTask）。
                    permission_allowed, permission_reason = self.__check_tool_permission(
                        tool_call_id, tool_name, parsed_arguments
                    )
                    if not permission_allowed:
                        tool_result = {
                            "cancelled": True,
                            "error": permission_reason or "用户拒绝执行该工具",
                        }
                        debug(
                            f"LoopTask 工具被用户拒绝: name={tool_name}, id={tool_call_id}",
                            "warning",
                        )
                    else:
                        set_checkpoint_context(
                            self.session_id,
                            self.__run_id,
                            tool_call_id,
                        )
                        if tool_name in OPAQUE_TOOLS:
                            record_opaque_mutation(
                                tool_name,
                                f"{tool_name} 可能改动工作区，无法自动按文件回退",
                            )

                        if tool_name == "ask_user_question":
                            tool_result = self.__ask_user_questions(
                                tool_call_id,
                                parsed_arguments,
                            )
                        elif tool_name == "run_bash_command":
                            def _on_bash_output(stream_name, line, _id=tool_call_id):
                                self.__send_ui(
                                    aup.ToolCallProgress(
                                        tool_call_id=_id,
                                        stream=str(stream_name or "stdout"),
                                        delta=str(line or ""),
                                    )
                                )

                            tool_result = run_bash_command_tool(
                                parsed_arguments if isinstance(parsed_arguments, dict) else {},
                                on_output=_on_bash_output,
                                cancel_event=self.__cancel_event,
                            )
                        elif tool_name == "convert_document":
                            def _on_convert_progress(stream_name, line, _id=tool_call_id):
                                self.__send_ui(
                                    aup.ToolCallProgress(
                                        tool_call_id=_id,
                                        stream=str(stream_name or "status"),
                                        delta=str(line or ""),
                                    )
                                )

                            from Tools.DocumentConverter import convert_document

                            args = (
                                parsed_arguments
                                if isinstance(parsed_arguments, dict)
                                else {}
                            )
                            tool_result, tool_cancelled = self.__run_interruptible(
                                lambda: convert_document(
                                    input_path=str(args.get("input_path") or ""),
                                    output_format=str(args.get("output_format") or ""),
                                    output_path=args.get("output_path"),
                                    overwrite=bool(args.get("overwrite", False)),
                                    timeout=int(args.get("timeout", 300) or 300),
                                    on_progress=_on_convert_progress,
                                ),
                                label=tool_name,
                            )
                            if tool_cancelled:
                                tool_result = {
                                    "success": False,
                                    "error": "用户取消了工具执行",
                                    "cancelled": True,
                                }
                        else:
                            tool_result, tool_cancelled = self.__run_interruptible(
                                lambda tc=tool_call: main_tool_call([tc], self.pipe_conn),
                                label=tool_name or "tool",
                            )
                            if tool_cancelled:
                                tool_result = {
                                    "error": "用户取消了工具执行",
                                    "cancelled": True,
                                }
            except Exception as exc:
                tool_result = {"error": str(exc)}
                debug(f"LoopTask 工具调用失败: {tool_name}: {exc}", "error")
            finally:
                clear_checkpoint_context()

            result_text = json.dumps(
                {"result": tool_result},
                ensure_ascii=False,
                default=str,
            )
            # 关键不变量：每条 assistant.tool_calls 都必须有对应 role=tool 消息
            # 紧跟其后，否则下游发给上游时触发 2013 (tool call result does not
            # follow tool call) 错误，整个会话不可恢复。这里即使 History_append
            # 抛异常，也要兜底写入一条 error tool 消息，不让 for 循环提前退出，
            # 避免后续 tool_call 在历史里出现"无配对 tool 消息"的破洞。
            try:
                history = History_append(
                    role="tool",
                    content=result_text,
                    session_id=self.session_id,
                    tool_call_id=tool_call_id,
                )
            except Exception as append_exc:
                # 兜底写入失败标记，至少保证 id 对应关系不断。
                # 用 try/except 嵌套是因为 History_append 抛异常后不能让它再
                # 影响主流程；这里如果连兜底都失败，记日志后继续（不 re-raise），
                # 让外层 caller 决定如何处理整个 __execute_tools 的失败。
                debug(
                    f"LoopTask 工具结果写入历史失败，已记录失败标记: "
                    f"id={tool_call_id}, name={tool_name}, err={append_exc}",
                    "error",
                )
                try:
                    History_append(
                        role="tool",
                        content=json.dumps(
                            {"result": {"error": f"history append failed: {append_exc}"}},
                            ensure_ascii=False,
                        ),
                        session_id=self.session_id,
                        tool_call_id=tool_call_id,
                    )
                except Exception as fallback_exc:
                    debug(
                        f"LoopTask 工具结果兜底写入也失败: "
                        f"id={tool_call_id}, err={fallback_exc}",
                        "error",
                    )
                history = None  # 让下面 if history is None 分支处理
            if history is None:
                raise RuntimeError("工具结果写入会话历史失败")

            # take_screenshot 成功后自动附带图片，下一轮 LLM 才能"看见"画面。
            # 截图用完即弃：不写进会话历史（避免图片在历史里越积越多撑爆上下文），
            # 改为本任务实例临时持有，本轮请求注入后即清空。历史只留纯文本提示。
            screenshot_path = extract_screenshot_path(tool_name, tool_result)
            if screenshot_path:
                vision_ok = current_model_supports_vision()
                reminder = (
                    "<system-reminder>\n"
                    f"take_screenshot 已保存截图: {screenshot_path}\n"
                    + (
                        "该截图已作为本轮视觉输入附带在下方，请直接根据画面内容继续作答，"
                        "不要再要求用户手动粘贴或发送路径。注意：截图仅在本次请求可见，"
                        "后续轮次若需回顾请重新调用 take_screenshot。\n"
                        if vision_ok
                        else "当前模型不支持视觉，无法读取像素；请告知用户切换到 "
                        "capabilities.vision=true 的模型，或改用文字描述。\n"
                    )
                    + "</system-reminder>"
                )
                # 仅视觉模型下才临时持有截图路径，用于本轮注入；非视觉模型持有无意义。
                if vision_ok:
                    self.__pending_vision_images.append(screenshot_path)
                history = History_append(
                    role="user",
                    content=reminder,
                    session_id=self.session_id,
                )
                if history is None:
                    raise RuntimeError("截图提示消息写入会话历史失败")
                debug(
                    f"LoopTask 已暂存截图视觉输入: {screenshot_path}, "
                    f"vision={vision_ok}（用完即弃，不写历史）"
                )

            tool_results.append(
                {
                    "tool_call_id": tool_call_id,
                    "name": tool_name,
                    "result": tool_result,
                }
            )
            try:
                result_path = save_tool_result(
                    self.session_id,
                    tool_call_id,
                    tool_name,
                    arguments,
                    tool_result,
                    run_id=self.__run_id,
                )
                debug(f"LoopTask 工具结果已保存: {result_path}")
            except (OSError, TypeError, ValueError) as exc:
                # 工具已执行成功时，归档失败不应改变工具本身的执行结果。
                debug(f"LoopTask 保存工具结果失败: {exc}", "error")
            self.__send_ui(aup.ToolCallEnd(tool_call_id=tool_call_id))
            self.__send_ui(
                aup.ToolCallResult(
                    tool_call_id=tool_call_id,
                    content=result_text,
                )
            )
            debug(f"LoopTask 工具执行完成: name={tool_name}, id={tool_call_id}")
            if self.__cancel_event.is_set():
                break
        return tool_results, history

    def start(self):
        if self.__running:
            raise RuntimeError("LoopTask 已在运行")
        self.__running = True
        self.__cancel_event.clear()
        self.__Loop_end_condition = False
        self.__run_id = str(uuid.uuid4())
        # 重置真实上下文缓存：每个 run 独立，避免上一次任务的真实 usage 残留到本次。
        self.__last_real_context_tokens = 0
        round_number = 0
        final_content = None
        token_totals = {
            "input_tokens": 0,
            "output_tokens": 0,
            "total_tokens": 0,
        }
        debug(
            f"LoopTask 开始: session_id={self.session_id}, run_id={self.__run_id}, "
            f"tools={len(self.__tool_definitions)}"
        )
        self.__send_ui(aup.RunStarted(run_id=self.__run_id))

        try:
            prompt_text, prompt_images = normalize_user_prompt(self.start_prompt)
            if not self.__cancel_event.is_set():
                try:
                    title_token_usage, title_cancelled = self.__run_interruptible(
                        lambda: Session_AI_update_Title(
                            self.session_id,
                            prompt_text,
                            pipe_conn=self.pipe_conn,
                        )
                        or {},
                        label="标题生成",
                    )
                    if not title_cancelled:
                        for token_key in token_totals:
                            try:
                                token_totals[token_key] += int(
                                    (title_token_usage or {}).get(token_key) or 0
                                )
                            except (TypeError, ValueError):
                                pass
                except Exception as exc:
                    # 标题生成失败不影响主任务。
                    debug(f"LoopTask 更新会话标题失败: {exc}", "warning")

            if self.__cancel_event.is_set():
                debug(
                    f"LoopTask 在启动阶段取消: session_id={self.session_id}",
                    "warning",
                )
            else:
                history = History_append(
                    role="user",
                    content=build_user_content(prompt_text, prompt_images),
                    session_id=self.session_id,
                )
                if history is None:
                    raise RuntimeError(
                        f"会话 {self.session_id} 不存在，无法启动 LoopTask"
                    )

                while not self.__Loop_end_condition:
                    if self.__cancel_event.is_set():
                        debug(
                            f"LoopTask 已取消: session_id={self.session_id}",
                            "warning",
                        )
                        break

                    round_number += 1
                    debug(f"LoopTask 第 {round_number} 轮请求 LLM")
                    history = get_active_context(self.session_id)
                    if history is None:
                        raise RuntimeError("无法读取模型 active context")
                    # 注入本轮临时截图（用完即弃）：合并到最后一条 user 消息，
                    # 不写磁盘、不污染 active_context，发完即清空。
                    if self.__pending_vision_images:
                        history = inject_ephemeral_images(
                            history, self.__pending_vision_images
                        )
                        debug(
                            f"LoopTask 本轮注入临时截图: "
                            f"{len(self.__pending_vision_images)} 张"
                        )
                        self.__pending_vision_images.clear()
                    # 注入会话背景信息（时间/工作目录/环境/地理）：用完即弃，
                    # 不写会话历史，仅作用于本轮请求。属会话内容层编排，由
                    # LoopTask 触发；底层 LLM_Com 不再关心背景信息。
                    history = inject_context_reminders(history)
                    current_mode = load_permission_mode()
                    effective_tools = self.__tool_definitions if current_mode != "ask" else None
                    llm_response, llm_cancelled = self.__run_interruptible(
                        lambda: SendMsgToLLMif(
                            history,
                            effective_tools,
                        ),
                        label="LLM",
                    )
                    if llm_cancelled or self.__cancel_event.is_set():
                        debug(
                            f"LoopTask 在 LLM 等待中取消: session_id={self.session_id}",
                            "warning",
                        )
                        break
                    # LLM 接口标准返回 JSON 字符串；也兼容测试用 dict。
                    parsed_response = (
                        json.loads(llm_response)
                        if isinstance(llm_response, str)
                        else llm_response
                    )
                    self.__parser.parse(parsed_response)
                    if self.__parser.has_error():
                        raise RuntimeError(
                            f"LLM 调用失败: {self.__parser.get_error()}"
                        )
                    if self.__cancel_event.is_set():
                        debug(
                            f"LoopTask 在 LLM 返回后取消: session_id={self.session_id}",
                            "warning",
                        )
                        break

                    content = self.__parser.get_content()
                    tool_calls = self.__parser.get_tool_calls()
                    finish_reason = self.__parser.get_finish_reason()
                    token_usage = self.__parser.get_token_usage()
                    # 记录最近一轮真实输入 token（含 system+messages+tools，最准确的当前上下文占用）。
                    # input_tokens>0 表示上游返回了真实 usage；==0（模型不返回 usage）则不覆盖，
                    # 上报时回退到 ContextManager 的 active_tokens 估算值。
                    real_input = int(token_usage.get("input_tokens") or 0)
                    if real_input > 0:
                        self.__last_real_context_tokens = real_input
                    for token_key in token_totals:
                        try:
                            token_totals[token_key] += int(
                                token_usage.get(token_key) or 0
                            )
                        except (TypeError, ValueError):
                            pass
                    debug(
                        f"LoopTask 第 {round_number} 轮响应: "
                        f"finish_reason={finish_reason}, "
                        f"tool_calls={len(tool_calls)}, tokens={token_usage}"
                    )

                    if content:
                        final_content = content
                        debug(f"LoopTask AI 回复: {content}")
                        self.__send_text_to_ui(content)

                    tool_results = []
                    if tool_calls:
                        tool_results, history = self.__execute_tools(
                            tool_calls,
                            history,
                        )
                        if self.__cancel_event.is_set():
                            debug(
                                f"LoopTask 在工具执行后取消: session_id={self.session_id}",
                                "warning",
                            )
                            break
                    elif content:
                        history = History_append(
                            role="assistant",
                            content=content,
                            session_id=self.session_id,
                        )
                        if history is None:
                            raise RuntimeError("AI 回复写入会话历史失败")

                    # 历史已更新（工具结果或 assistant 文本已 append），active_tokens
                    # 已由 build 刷新到 context_state；中途上报一次，让 UI 底部状态栏
                    # 实时显示上下文增长，而非等到整轮 RunFinished 才更新。
                    self.__send_context_progress()

                    context = {
                        "task": self,
                        "session_id": self.session_id,
                        "run_id": self.__run_id,
                        "round": round_number,
                        "content": content,
                        "tool_calls": tool_calls,
                        "tool_results": tool_results,
                        "finish_reason": finish_reason,
                        "token_usage": token_usage,
                    }
                    self.__Loop_end_condition = self.__condition_reached(context)
                    debug(
                        f"LoopTask 结束条件检测: reached={self.__Loop_end_condition}"
                    )

                    # 暂时注释掉这段强制继续的逻辑，避免死循环
                    # if (
                    #     not self.__Loop_end_condition
                    #     and not tool_calls
                    #     and not self.__cancel_event.is_set()
                    # ):
                    #     history = History_append(
                    #         role="user",
                    #         content="任务尚未达到外部结束条件，请继续处理。",
                    #         session_id=self.session_id,
                    #     )
                    #     if history is None:
                    #         raise RuntimeError("继续任务提示写入会话历史失败")

            context_state = load_context_state(self.session_id)
            context_config = context_state.get("config") or {}
            # Done 提示展示整个会话累计消耗，而不是单次 LoopTask。
            session_tokens = add_session_token_usage(self.session_id, token_totals)
            self.__send_ui(
                aup.RunFinished(
                    metadata={
                        "cancelled": self.__cancel_event.is_set(),
                        "rounds": round_number,
                        "input_tokens": session_tokens["input_tokens"],
                        "output_tokens": session_tokens["output_tokens"],
                        "total_tokens": session_tokens["total_tokens"],
                        "loop_input_tokens": token_totals["input_tokens"],
                        "loop_output_tokens": token_totals["output_tokens"],
                        "loop_total_tokens": token_totals["total_tokens"],
                        # 上下文用量：优先用最近一轮真实 prompt_tokens（含 system+messages+tools，
                        # 最准）；本轮若没拿到真实 usage（首轮前取消/模型不返回）则回退估算值。
                        "context_tokens": self.__last_real_context_tokens
                        or int(context_state.get("active_tokens") or 0),
                        "context_limit_tokens": int(
                            context_config.get("max_tokens") or 0
                        ),
                        # 当前 role 文件名，供 UI 底部状态栏显示。
                        "role": get_current_role(),
                    }
                )
            )
            debug(
                f"LoopTask 结束: session_id={self.session_id}, "
                f"cancelled={self.__cancel_event.is_set()}, rounds={round_number}"
            )
            return final_content
        except Exception as exc:
            debug(
                f"LoopTask 执行失败: session_id={self.session_id}, error={exc}",
                "error",
            )
            self.__send_ui(aup.RunError(message=str(exc)))
            return None
        finally:
            self.__running = False