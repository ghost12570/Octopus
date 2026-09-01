"""
LLM 客户端封装 —— SkillGenerator 专用。

复用项目 config/config.json 中的模型配置，兼容 OpenAI 接口规范。
生成器只做"单轮文本对话"（不需要工具调用），所以这里做了极简封装：
  1. 读 config.json -> 取 model_select -> 拿 api_key / base_url / ModelID
  2. 发送 chat completion 请求
  3. 返回纯文本（content）或 error 信息

如果 config.json 不存在或不可用，回退到用户手动输入的临时配置。
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Optional

from openai import OpenAI

# 项目根目录：SkillGenerator/llm_client.py 往上三层
_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
_CONFIG_PATH = _PROJECT_ROOT / "config" / "config.json"


def load_model_config(config_path: Optional[str] = None) -> dict | None:
    """从项目 config.json 读取当前选中模型的配置。

    Returns:
        包含 api_key / base_url / ModelID / capabilities 的 dict，失败返回 None。
    """
    path = Path(config_path) if config_path else _CONFIG_PATH
    if not path.exists():
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            config = json.load(f)
        model_select = config.get("model_select", "model1")
        model_config = config.get(model_select, {})
        if not model_config:
            return None
        return {
            "api_key": model_config.get("api_key", "sk-no-key"),
            "base_url": model_config.get("base_url", "http://localhost:8000/v1"),
            "model": model_config.get("ModelID", "gpt-4o"),
            "capabilities": model_config.get("capabilities", {}),
        }
    except (json.JSONDecodeError, OSError):
        return None


def list_available_models(config_path: Optional[str] = None) -> list[str]:
    """列出 config.json 中所有可用模型的 key（供用户选择）。"""
    path = Path(config_path) if config_path else _CONFIG_PATH
    if not path.exists():
        return []
    try:
        with open(path, "r", encoding="utf-8") as f:
            config = json.load(f)
        # 排除非模型字段
        skip_keys = {"model_select", "permission_mode"}
        return [k for k in config.keys() if k not in skip_keys]
    except (json.JSONDecodeError, OSError):
        return []


def get_current_model_name(config_path: Optional[str] = None) -> str:
    """返回当前选中模型的友好名称。"""
    path = Path(config_path) if config_path else _CONFIG_PATH
    if not path.exists():
        return "未知"
    try:
        with open(path, "r", encoding="utf-8") as f:
            config = json.load(f)
        return config.get("model_select", "未知")
    except (json.JSONDecodeError, OSError):
        return "未知"


def _call_llm_raw(
    system_prompt: str,
    user_prompt: str,
    api_key: str,
    base_url: str,
    model: str,
    max_tokens: int,
    temperature: float,
    timeout: int,
    messages: list[dict] | None = None,
) -> tuple[str, str | None, str | None]:
    """底层调用，返回 (content, finish_reason, error)。

    messages 优先于 system_prompt/user_prompt（用于续写场景携带历史消息）。
    """
    try:
        client = OpenAI(api_key=api_key, base_url=base_url)
        if messages is None:
            messages = [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ]
        response = client.chat.completions.create(
            model=model,
            messages=messages,
            stream=False,
            max_tokens=max_tokens,
            temperature=temperature,
            timeout=timeout,
        )
        content = response.choices[0].message.content or ""
        finish_reason = response.choices[0].finish_reason
        return content.strip(), finish_reason, None
    except Exception as e:
        return "", None, f"LLM 调用失败: {e}"


def call_llm(
    system_prompt: str,
    user_prompt: str,
    api_key: str | None = None,
    base_url: str | None = None,
    model: str | None = None,
    max_tokens: int = 16384,
    temperature: float = 0.7,
    timeout: int = 180,
) -> tuple[str, str | None]:
    """调用大模型（带自动续写），返回 (content, error)。

    优先使用传入的 api_key/base_url/model；否则从 config.json 读取。
    如果模型输出因 max_tokens 截断（finish_reason == "length"），
    会自动发续写请求补全内容，最多续写 3 轮。

    Args:
        system_prompt: 系统提示词
        user_prompt: 用户提示词（包含完整的生成需求）
        api_key / base_url / model: 可选的手动配置，覆盖 config.json
        max_tokens: 单次请求输出上限（默认 16384）
        temperature: 采样温度
        timeout: 请求超时秒数

    Returns:
        (content, None) 成功 | ("", error_msg) 失败
    """
    # 如果调用方没有显式传参，从 config.json 读
    if not api_key or not base_url or not model:
        cfg = load_model_config()
        if cfg:
            api_key = api_key or cfg["api_key"]
            base_url = base_url or cfg["base_url"]
            model = model or cfg["model"]
        else:
            return "", "无法读取模型配置：config.json 不存在或格式错误，也没有手动传入 api_key/base_url/model"

    # 第一次调用
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]
    content, finish_reason, error = _call_llm_raw(
        system_prompt, user_prompt, api_key, base_url, model,
        max_tokens, temperature, timeout, messages,
    )
    if error:
        return "", error

    # 如果没截断，直接返回
    if finish_reason != "length":
        return content, None

    # ===== 截断了，开始自动续写 =====
    # 把已生成的内容作为 assistant 消息追加，然后让模型继续
    full_content = content
    max_continuations = 3

    for i in range(max_continuations):
        # 追加 assistant 消息（已生成的部分）
        messages.append({"role": "assistant", "content": full_content})
        # 续写指令：让模型从断点继续输出，不要重复
        messages.append({
            "role": "user",
            "content": "你的输出被截断了。请从上次断开的精确位置继续输出剩余的 JSON 内容，不要重复已输出的内容，不要加任何解释，直接继续。",
        })

        chunk, chunk_finish, chunk_error = _call_llm_raw(
            system_prompt, user_prompt, api_key, base_url, model,
            max_tokens, temperature, timeout, messages,
        )
        if chunk_error:
            # 续写失败，返回已有的部分（让调用方尝试修复）
            break

        full_content += chunk

        if chunk_finish != "length":
            # 不再截断，完成
            break

    return full_content, None