import json
from typing import Literal  # 用于限定 model_level 只能取指定字面量

#input: 1.role  2.message 3.tools  4.model_config：effort、stream、tempture、max_completion_tokens	、timeout

from LLM.LLM_Com import SendMsgToLLM_OpenAI
from Common.debug_log import debug


def SendMsgToLLMif(inmessage: list, tools: list | None = None, model_level: Literal["low","medium","high"] = "high"):
    """发送消息到大模型接口。

    Args:
        inmessage: 消息列表。
        tools: 可选的工具定义列表，无则传 None。
        model_level: 模型档位，限定为 low/medium/high，默认 high。

    Returns:
        str: LLM 响应的 JSON 字符串。结构由 LLM_Com.LLMResult_to_json 产生，包含：
            content / tool_calls / finish_reason / tokens{input,output,total} / error
        调用方应交给本模块的 LLM_Response_Parser 解析后取用各字段。
    """
    # SendMsgToLLM_OpenAI 现在直接返回 JSON 字符串，不再包装对象
    return SendMsgToLLM_OpenAI(inmessage, tools)


class LLM_Response_Parser:
    """LLM 响应解析器（实例复用型）。

    SendMsgToLLMif 直接返回 JSON 字符串，结构由 LLM_Com.LLMResult_to_json 产生：
        content / tool_calls / finish_reason / tokens{input,output,total} / error

    设计：一个会话/循环只创建一个 parser 实例，循环内每轮 LLM 返回后调用
    parse(response) 喂入新响应，再用各 getter 取字段。避免"聊一句 new 一个对象"。
    对应 Agent 新循环（替代 SessionControl 旧主循环）。
    """

    def __init__(self):
        # 初始无响应，_data 为空 dict，_parsed 标记是否已喂入过响应
        self._data: dict = {}
        self._parsed: bool = False

    def parse(self, response):
        """喂入一次 LLM 响应并解析。返回 self，便于链式调用。

        Args:
            response: JSON 字符串或 dict（SendMsgToLLMif 的标准返回是 JSON 字符串）。
        """
        self._data = self._normalize(response)
        self._parsed = True
        return self

    @staticmethod
    def _normalize(response) -> dict:
        """把响应统一转成 dict。失败返回带 error 的 dict。"""
        # 已经是 dict（测试或直接构造场景）
        if isinstance(response, dict):
            return response
        # JSON 字符串（SendMsgToLLMif 的标准返回形态）
        if isinstance(response, str):
            try:
                data = json.loads(response)
                return data if isinstance(data, dict) else {"error": "LLM 响应非 JSON 对象", "content": response}
            except json.JSONDecodeError:
                debug(f"LLM 响应 JSON 解析失败: {response}", "error")
                return {"error": "LLM 响应 JSON 解析失败", "content": response}
        # 其它未知类型
        return {"error": f"不支持的响应类型: {type(response)}", "content": None}

    def _ensure_parsed(self):
        """防御：未 parse 就取字段时给出明确错误，避免静默返回 None。"""
        if not self._parsed:
            debug("LLM_Response_Parser: 尚未调用 parse(response)，取到的字段为空", "warning")

    def get_raw(self) -> dict:
        """获取解析后的完整 dict，调试或扩展用。"""
        self._ensure_parsed()
        return self._data

    def get_content(self):
        """获取 LLM 文本回复（assistant 文本部分）。"""
        self._ensure_parsed()
        return self._data.get("content")

    def get_response_message(self):
        """获取 LLM 文本回复（get_content 的语义别名，兼容旧调用）。"""
        return self.get_content()

    def get_tool_calls(self):
        """获取工具调用列表（标准 list[dict]，每项含 id/type/function{name,arguments}）。"""
        self._ensure_parsed()
        return self._data.get("tool_calls") or []

    def get_finish_reason(self):
        """获取结束原因，常见值：stop（正常结束）、tool_calls（需执行工具）。"""
        self._ensure_parsed()
        return self._data.get("finish_reason")

    def get_token_usage(self) -> dict:
        """获取 token 用量 dict，含 input_tokens/output_tokens/total_tokens。"""
        self._ensure_parsed()
        return self._data.get("tokens") or {}

    def get_token(self, key: str, default=0):
        """安全取 token 子字段（input_tokens/output_tokens/total_tokens）。"""
        return self.get_token_usage().get(key, default)

    def get_error(self):
        """获取错误信息；非 None 表示请求失败，调用方应中止或重试。"""
        self._ensure_parsed()
        err = self._data.get("error")
        if err is not None:
            return err
        if self.get_finish_reason() == "length":
            return "模型输出达到最大 Token 上限（max_tokens/max_output_tokens）被截断，请尝试缩短上下文或调大限制。"
        return None

    # ---------- 便捷布尔判断 ----------
    def is_tool_calls(self) -> bool:
        """是否触发了工具调用（finish_reason == 'tool_calls' 且 tool_calls 非空）。"""
        return self.get_finish_reason() == "tool_calls" and bool(self.get_tool_calls())

    def is_stop(self) -> bool:
        """是否为正常文本结束（finish_reason == 'stop'）。"""
        return self.get_finish_reason() == "stop"

    def has_error(self) -> bool:
        """是否发生错误。"""
        return self.get_error() is not None