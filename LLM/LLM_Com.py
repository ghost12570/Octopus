from openai import OpenAI
import json
from dataclasses import dataclass, field
from pathlib import Path


from Common.debug_log import debug
model_name = None

# 期望的单轮输出 token 上限（工作期望值）。
# 取值依据：主流 agent（Cline 默认 8192、Claude Code 用 API 默认）多落在 8k 量级；
# 8192 足够覆盖单轮工具调用（含写几百行脚本塞进 create_file 的 arguments），
# 又不至于像 128k 理论上限那样让单轮又慢又贵。模型真实上限更低时按 min() 收敛。
DESIRED_OUTPUT_TOKENS = 8192
# 未在 config 中声明 max_output_tokens 的模型，回退用的保守输出上限（单位 token）。
DEFAULT_MAX_OUTPUT_TOKENS = 8192


def _resolve_max_tokens(model_config: dict) -> int:
    """计算本次请求应传给上游的 max_tokens。

    规则：min(工作期望值, 该模型真实输出上限)，两者取小，保证既不低于期望、
    又绝不超出模型上限（否则部分上游会直接 400）。
    模型上限取自 config.json 中 capabilities.max_output_tokens；
    未声明时回退 DEFAULT_MAX_OUTPUT_TOKENS，再与期望值取小。
    """
    capabilities = model_config.get("capabilities") or {}
    model_max = int(capabilities.get("max_output_tokens") or DEFAULT_MAX_OUTPUT_TOKENS)
    return min(DESIRED_OUTPUT_TOKENS, model_max)


def get_current_context_limit() -> int:
    """读取当前选中模型（config.json model_select）的上下文上限 token 数。

    取 model_select -> capabilities.context_tokens；未声明或读失败回退 400K
    （与 ContextConfig 默认值一致，保证降级安全）。供 ContextManager 裁剪预算
    与 UI 底部状态栏共用，使上下文上限跟随当前模型而非写死。
    """
    config = _load_file("./config/config.json", as_json=True)
    if not isinstance(config, dict):
        return 400 * 1024
    model_select = config.get("model_select", "model1")
    model_config = config.get(model_select, {}) or {}
    capabilities = model_config.get("capabilities") or {}
    return int(capabilities.get("context_tokens") or 400 * 1024)


def _resolve_input_budget(model_config: dict) -> int:
    """计算本次请求允许的输入 token 预算（出口拦截阈值）。

    规则：(模型上下文上限 - 输出预留) * 0.85：
      - context_tokens 取自 config.json capabilities.context_tokens，未声明回退 400k；
      - 输出预留取 _resolve_max_tokens（已与 max_output_tokens 取小）；
      - 0.85 留 15% 余量给系统注入 reminder、上游计费偏差、token 估算误差，
        避免贴着上限触发上游 400。
    各模型自适应：minimax-m3(1M) -> ~864k；qwen2.5(32k) -> ~20k。
    """
    # 复用 get_current_context_limit 的读取口径，避免两处各读各的不一致。
    context_tokens = get_current_context_limit()
    output_reserve = _resolve_max_tokens(model_config)
    budget = (context_tokens - output_reserve) * 0.85
    return int(max(0, budget))


@dataclass
class TokenUsage:
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0


@dataclass
class LLMResult:
    content: str | None = None
    tool_calls: list | None = None
    finish_reason: str | None = None
    tokens: TokenUsage = field(default_factory=TokenUsage)
    error: str | None = None


def _serialize_tool_call(tool_call) -> dict:
    """把单个 OpenAI tool_call 对象展平为可 JSON 序列化的标准字典。

    标准结构：{id, type, function{name, arguments}}，与 OpenAI 接口规范一致，
    便于 LLM_Response_Parser 解析及历史记录回填。
    """
    # 优先按对象属性访问（OpenAI SDK 的 ChatCompletionMessageToolCall）
    if hasattr(tool_call, "id") and hasattr(tool_call, "function"):
        return {
            "id": tool_call.id,
            "type": getattr(tool_call, "type", "function"),
            "function": {
                "name": tool_call.function.name,
                "arguments": tool_call.function.arguments,
            },
        }
    # 兜底：本身已是字典则原样返回
    if isinstance(tool_call, dict):
        return tool_call
    return {}


def LLMResult_to_json(result: LLMResult) -> str:
    """把 LLMResult 对象序列化为 JSON 字符串返回。

    统一返回格式，供 LLM_Response_Parser 解析。结构：
    {
        "content": str | null,              # LLM 文本回复
        "tool_calls": [                     # 工具调用列表（展平后的标准结构）
            {"id","type","function":{"name","arguments"}}, ...
        ],
        "finish_reason": str | null,        # 结束原因：stop / tool_calls 等
        "tokens": {                         # token 用量
            "input_tokens": int,
            "output_tokens": int,
            "total_tokens": int
        },
        "error": str | null                 # 错误信息，非 null 表示请求失败
    }
    """
    payload = {
        "content": result.content,
        "tool_calls": [_serialize_tool_call(tc) for tc in (result.tool_calls or [])] or None,
        "finish_reason": result.finish_reason,
        "tokens": {
            "input_tokens": result.tokens.input_tokens,
            "output_tokens": result.tokens.output_tokens,
            "total_tokens": result.tokens.total_tokens,
        },
        "error": result.error,
    }
    return json.dumps(payload, ensure_ascii=False)


def _to_int(value, default: int = 0) -> int:
    try:
        return int(value) if value is not None else default
    except (TypeError, ValueError):
        return default


def _calc_token_usage(messages: list, tools: list | None = None, model: str = "gpt-4o") -> dict:
    """在发送请求前按统一口径统计输入 token。

    复用 Common.token_estimator.estimate_request_tokens：文本走 tiktoken，
    图片走像素面积 tile 公式，不再把图片 base64 当普通文本虚高估算。
    保留 model 字段以兼容旧调用方读取。
    """
    from Common.token_estimator import estimate_request_tokens

    info = estimate_request_tokens(messages, tools)
    return {
        "model": model,
        "message_tokens": info["message_tokens"],
        "tool_tokens": info["tool_tokens"],
        "image_tokens": info["image_tokens"],
        "image_count": info["image_count"],
        "input_tokens": info["input_tokens"],
    }


def _print_token_usage(tag: str, usage_info: dict | None):
    global model_name
    if not usage_info:
        return

    debug(
        f"[{tag}] model={model_name} "
        f"message_tokens={usage_info['message_tokens']} "
        f"tool_tokens={usage_info['tool_tokens']} "
        f"image_tokens={usage_info.get('image_tokens', 0)} "
        f"image_count={usage_info.get('image_count', 0)} "
        f"input_tokens={usage_info['input_tokens']}"
    )



def _load_file(path: str, as_json: bool = False):
    """读取文本或 JSON 文件，统一返回错误字符串。

    诊断要点：本工程多处使用相对路径（如 ``./config/config.json``），最终能否命中
    取决于进程 cwd。多进程架构下子进程 cwd 可能不是项目根目录，触发 FileNotFoundError。
    故在读取前先记录 cwd 与目标解析绝对路径，出错时再补出父目录是否存在、列目录等线索，
    便于定位是"文件真没了"还是"cwd 跑偏"。
    """
    cwd = Path.cwd()                          # 当前进程工作目录（相对路径解析基准）
    target = Path(path).expanduser()          # 目标路径（保留原始形态，含 ~ 展开）
    resolved = target.resolve() if target.is_absolute() else (cwd / path).resolve()
    exists = target.exists()                  # 用原始相对路径探测，反映 cwd 真实命中情况
    # 读取前先落一条诊断：pid + cwd + 目标 + 解析绝对路径 + 是否命中，供出错时回溯
    debug(
        f"_load_file pid={__import__('os').getpid()} path={path} "
        f"cwd={cwd} resolved={resolved} exists={exists} as_json={as_json}",
        "info",
    )
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f) if as_json else f.read().strip()
    except FileNotFoundError:
        # 文件没命中：补出父目录是否存在、目录内 config 相关条目，区分"路径错"还是"文件缺"
        parent = target.parent
        parent_exists = parent.exists()
        # 列出父目录下与目标同前缀的条目（如 config/ 下所有文件），帮助确认目录到底在哪
        sibling_hint = ""
        try:
            if parent_exists:
                siblings = [p.name for p in parent.iterdir()]
                sibling_hint = f" siblings={siblings[:10]}"
        except OSError as exc:
            sibling_hint = f" siblings_read_err={exc}"
        msg = (
            f"Error in SendMsgToLLM: {path} 文件不存在 | "
            f"cwd={cwd} resolved={resolved} parent_exists={parent_exists}{sibling_hint}"
        )
        debug(msg, "error")
        return msg
    except UnicodeDecodeError:
        msg = f"Error in SendMsgToLLM: {path} 编码不是 UTF-8 | resolved={resolved}"
        debug(msg, "error")
        return msg
    except json.JSONDecodeError as e:
        msg = f"Error in SendMsgToLLM: {path} 不是合法 JSON: {e} | resolved={resolved}"
        debug(msg, "error")
        return msg
    except OSError as e:
        msg = f"Error in SendMsgToLLM: 读取 {path} 失败: {e} | resolved={resolved}"
        debug(msg, "error")
        return msg



def SendMsgToLLM_OpenAI(inmessage: list, tools: list | None = None):
    global model_name
    import os as _os  # 仅取 pid 用于诊断，避免污染模块顶层 import
    # 入口诊断：记录是哪个进程/线程发起请求、消息条数、是否带工具，便于和后续报错行对号
    debug(
        f"SendMsgToLLM_OpenAI enter pid={_os.getpid()} "
        f"msgs={len(inmessage) if isinstance(inmessage, list) else 'n/a'} "
        f"tools={len(tools) if isinstance(tools, list) else tools}",
        "info",
    )
    # 读取模型配置。
    config = _load_file("./config/config.json", as_json=True)
    if not isinstance(config, dict):
        msg = str(config)
        debug(f"SendMsgToLLM_OpenAI 配置读取失败 pid={_os.getpid()} msg={msg}", "error")
        # 返回 JSON 字符串，统一格式供 LLM_Response_Parser 解析
        return LLMResult_to_json(LLMResult(content=msg, error=msg))

    # 根据配置选择当前模型。
    model_select = config.get("model_select", "model1")
    model_config = config.get(model_select, {})
    # 模型选择诊断：记录命中哪个 model_select 与 ModelID，确认配置口径与 UI 一致
    debug(
        f"SendMsgToLLM_OpenAI config ok pid={_os.getpid()} "
        f"model_select={model_select} ModelID={model_config.get('ModelID')} "
        f"base_url={model_config.get('base_url')}",
        "info",
    )

    # 初始化 OpenAI 兼容客户端（支持本地/代理 base_url）。
    client = OpenAI(
        api_key=model_config.get("api_key", "sk-no-key"),
        base_url=model_config.get("base_url", "http://localhost:8000/v1")
    )
    model_name = model_config.get("ModelID", "gpt-4o")
    from Common.image_message import (
        current_model_supports_vision,
        expand_messages_for_llm,
    )

    # 通信格式适配：历史中的 image_path 展开为 data URI；无视觉能力则降级为文本。
    # 会话背景信息（时间/工作目录/环境/地理）的注入已上移至 LoopTask 调用方，
    # 本层只负责把传入消息转成上游可接受的格式并发送，不再关心会话内容。
    request_messages = expand_messages_for_llm(
        inmessage,
        supports_vision=current_model_supports_vision(config),
    )
    usage_info = _calc_token_usage(messages=request_messages, tools=tools, model="gpt-4o")
    _print_token_usage("SendMsgToLLM", usage_info)
    # 出口拦截：按当前模型真实上下文上限留 15% 余量，替代旧的硬编码 400k。
    input_budget = _resolve_input_budget(model_config)
    if usage_info["input_tokens"] > input_budget:
        msg = (
            f"Error in SendMsgToLLM: 输入 token 数量 {usage_info['input_tokens']} "
            f"超过模型预算 {input_budget}（context_tokens 留 15% 余量）"
        )
        debug(msg, "error")
        # 返回 JSON 字符串，统一格式供 LLM_Response_Parser 解析
        return LLMResult_to_json(LLMResult(content=msg, error=msg))
    
    try:
        # 非流式请求，直接拿到完整响应。
        # max_tokens：显式传值，覆盖火山引擎等上游"不传则默认 4096"的行为，
        # 避免模型写超长工具参数（如大脚本塞进 create_file）时被 4096 截断、
        # 产生未闭合的非法 JSON arguments 污染会话历史。
        request_kwargs = {
            "model": model_name,
            "messages": request_messages,
            "stream": False,
            "timeout": 1000,
            "max_tokens": _resolve_max_tokens(model_config),
        }

        # 提取 reasoning_effort 配置，支持放在 model_config 根部或 capabilities 内。
        # 兼容性设计：若未配置则默认为 "high"（对齐 o1/o3-mini 的原有硬编码）；
        # 若配置为 "none"、None、False 或空字符串，则不传递此参数以兼容不支持此参数的本地/其他厂商模型。
        reasoning_effort = model_config.get("reasoning_effort")
        if reasoning_effort is None:
            capabilities = model_config.get("capabilities") or {}
            reasoning_effort = capabilities.get("reasoning_effort")

        if reasoning_effort is None:
            reasoning_effort = "high"

        if reasoning_effort is not False and reasoning_effort is not None:
            reasoning_effort_str = str(reasoning_effort).strip()
            if reasoning_effort_str and reasoning_effort_str.lower() not in ("none", "false"):
                request_kwargs["reasoning_effort"] = reasoning_effort_str

        if tools:
            request_kwargs["tools"] = tools #带上工具定义
            # 避免 Gemini OpenAI 兼容层在多工具并行回填时出现 function_response 数量校验失败。
            # request_kwargs["parallel_tool_calls"] = False
        ######################################################
        debug("请求已发送，等待响应...")
        import time
        from openai import APITimeoutError  # OpenAI SDK 的请求超时异常类型，用于识别"瞬时网络/上游卡顿"

        # 重试策略（按错误类型分档处理）：
        #   1) 超时（APITimeoutError / TimeoutError）→ 不等待退避，立即重发
        #      场景：上游瞬时拥塞、代理连接被掐断、读响应超时，重发大概率就能恢复。
        #   2) 其他错误（业务 4xx/5xx、网络断开、解析错误等）→ 等待 10 秒再重试，
        #      给上游/网关留出恢复窗口，避免打爆对方。
        #   3) 最多重试 3 次（加上原始 1 次，共 4 次尝试），全部失败则把最后一次的异常
        #      抛到外层 try/except，由它返回 JSON error 给 UI。
        max_retries = 3                    # 重试次数（不含原始那次，共 4 次尝试）
        normal_error_delay = 10           # 非超时错误的退避等待时间（秒）
        response = None                    # 请求成功后的响应对象
        last_error: Exception | None = None  # 记录最后一次失败原因，用于循环结束后排查

        def _is_timeout_error(e: Exception) -> bool:
            """判断异常是否属于请求超时（连接超时或读取超时）。

            优先用 OpenAI SDK 的 APITimeoutError 类型识别（最准确）；
            类型不命中时再兜底匹配字符串里的 timeout / timed out，
            以兼容部分上游/代理自己抛的、带 "timeout" 字样的非标异常。
            """
            if isinstance(e, (APITimeoutError, TimeoutError)):
                return True
            msg = str(e).lower()
            return "timeout" in msg or "timed out" in msg

        for attempt in range(max_retries + 1):  # 共尝试 1 + max_retries = 4 次
            try:
                # 第一次发请求时携带 reasoning_effort；如果上游以 400 拒绝且错误信息含
                # reasoning 字样，立即去掉该参数再发一次，命中"自愈路径"直接跳出重试循环。
                # （这是一次性的请求体改写，不计入下面的 max_retries 退避重试。）
                try:
                    response = client.chat.completions.create(**request_kwargs)  # 发送请求
                    break  # 成功则跳出重试循环
                except Exception as e:
                    err_str = str(e).lower()
                    if (
                        "reasoning_effort" in request_kwargs
                        and (
                            "reasoning_effort" in err_str
                            or "reasoning effort" in err_str
                            or "reasoning" in err_str
                        )
                    ):
                        debug(
                            f"检测到 reasoning_effort 相关的 400 错误/异常: {e}。"
                            f"正在尝试不带 reasoning_effort 参数重试...",
                            "warning",
                        )
                        request_kwargs.pop("reasoning_effort", None)  # 去掉不兼容参数
                        response = client.chat.completions.create(**request_kwargs)
                        break  # 自愈重试成功，跳出外层重试循环
                    # 不是 reasoning_effort 自愈场景，把异常向外抛给重试循环
                    raise
            except Exception as e:
                last_error = e
                is_timeout = _is_timeout_error(e)

                if is_timeout:
                    # 分支 1：超时 → 立即重发，不 sleep（瞬时错误通常下一次就好）
                    if attempt < max_retries:
                        debug(
                            f"第 {attempt + 1}/{max_retries + 1} 次请求超时，立即重发: {e}",
                            "warning",
                        )
                        continue  # 立刻进入下一轮重试
                    # 已达最大重试次数，照样抛到外层
                    debug(
                        f"已重试 {max_retries} 次仍超时，放弃重试: {e}",
                        "error",
                    )
                    raise

                # 分支 2：非超时错误 → 等 10 秒再重试；最后一次不 sleep，直接放弃
                if attempt < max_retries:
                    debug(
                        f"第 {attempt + 1}/{max_retries + 1} 次请求失败（非超时），"
                        f"等待 {normal_error_delay} 秒后重试: {e}",
                        "warning",
                    )
                    time.sleep(normal_error_delay)
                else:
                    # 已达最大重试次数，抛到外层 try/except，由它返回 JSON error 给 UI
                    debug(
                        f"已重试 {max_retries} 次仍失败，放弃重试: {e}",
                        "error",
                    )
                    raise
        ######################################################
        debug("LLM已响应")
        message = response.choices[0].message
        finish_reason = response.choices[0].finish_reason
   
        tool_calls_list = getattr(message, "tool_calls", None)
        usage = getattr(response, "usage", None)

        input_tokens = _to_int(
            getattr(usage, "prompt_tokens", None)
            if getattr(usage, "prompt_tokens", None) is not None
            else getattr(usage, "input_tokens", None)
        )
        output_tokens = _to_int(
            getattr(usage, "completion_tokens", None)
            if getattr(usage, "completion_tokens", None) is not None
            else getattr(usage, "output_tokens", None)
        )
        total_tokens = _to_int(getattr(usage, "total_tokens", None))
        if total_tokens == 0:
            total_tokens = input_tokens + output_tokens

        err_msg = None
        if finish_reason == "length":
            err_msg = "模型输出达到最大 Token 上限（max_tokens/max_output_tokens）被截断，请尝试缩短上下文或调大限制。"

        return LLMResult_to_json(LLMResult(
            content=message.content,
            tool_calls=tool_calls_list,
            finish_reason=finish_reason,
            tokens=TokenUsage(
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                total_tokens=total_tokens,
            ),
            error=err_msg,
        ))
    except Exception as e:
        msg = f"Error in SendMsgToLLM: {str(e)}"
        debug(msg, "error")
        # 返回 JSON 字符串，统一格式供 LLM_Response_Parser 解析
        return LLMResult_to_json(LLMResult(content=msg, error=msg))