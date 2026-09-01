"""会话上下文背景信息注入模块（时间/工作目录/环境/地理）。

按注入开关组装 <system-reminder> 块，合并为单条 user 消息追加到消息列表
末尾。这是「会话内容层面」的注入，由 LoopTask 在发送 LLM 请求前调用，
不写回会话历史，仅作用于本轮请求。

职责归属：背景信息注入属于会话内容编排，归会话控制层（LoopTask）触发；
底层通信模块 LLM_Com 不再关心背景信息，保持纯粹的「消息→请求→响应」职责。
本模块原位于 LLM_Com，由此迁出。开关状态每次现读磁盘（跨进程即时生效）。
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from Common.injection_config import (
    KEY_CURRENT_TIME,
    KEY_WORK_DIRECTORY,
    KEY_ENVIRONMENT,
    KEY_GEOLOCATION,
    is_injection_enabled,
)
from Common.env_info import collect_environment_info, collect_geolocation_info
from Common.paths import get_user_cwd


# 中文星期映射：与时间提醒文案逐字对齐（datetime.weekday() 返回 0=星期一）。
_WEEKDAYS_CN = (
    "星期一",
    "星期二",
    "星期三",
    "星期四",
    "星期五",
    "星期六",
    "星期日",
)


def build_context_reminders() -> list:
    """按注入开关组装 0~N 个 <system-reminder> 文本块。

    每个开关独立判断：开关关闭则不产出对应块。任何采集异常在各自块内降级，
    不阻断其它块。返回纯文本块列表（不含 role 包裹），由调用方合并为单条
    user 消息。开关状态每次现读磁盘（跨进程即时生效）。
    """
    reminders = []

    # 1. 当前时间提醒：保留改造前原文案（逐字对齐）。
    if is_injection_enabled(KEY_CURRENT_TIME):
        now = datetime.now()
        reminders.append(
            "<system-reminder>\n"
            f"当前本地时间: {now.strftime('%Y-%m-%d %H:%M:%S')}"
            f"（{_WEEKDAYS_CN[now.weekday()]}）\n"
            "</system-reminder>"
        )

    # 2. 当前工作目录提醒：从死代码 _LegacyStartSession 文案移植，改为请求级注入。
    if is_injection_enabled(KEY_WORK_DIRECTORY):
        cwd = str(get_user_cwd())
        reminders.append(
            "<system-reminder>\n"
            f"当前的工作目录是: {cwd},你对文件的edit、rename、delete操作都需要基于此目录下或者此目录的根目录，"
            f"涉及该目录外的操作需要额外确认，读文件不受限制。\n"
            "</system-reminder>"
        )

    # 3. 电脑环境信息提醒：OS/主机名/CPU/内存/Python/Git，采集函数内自带降级。
    if is_injection_enabled(KEY_ENVIRONMENT):
        env_text = collect_environment_info()
        reminders.append(f"<system-reminder>\n{env_text}\n</system-reminder>")

    # 4. 地理位置提醒：占位采集返回空串时跳过，避免注入空 <system-reminder> 块。
    if is_injection_enabled(KEY_GEOLOCATION):
        geo_text = collect_geolocation_info()
        if geo_text:
            reminders.append(f"<system-reminder>\n{geo_text}\n</system-reminder>")

    return reminders


def inject_context_reminders(messages: list | None) -> list:
    """浅拷贝消息列表并追加上下文 reminder（合并为单条 user 消息）。

    不写回会话历史，仅作用于本轮 API 调用。0~N 个 reminder 块用空行拼成单条
    user 消息（而非每块一条 user 消息），避免连续同 role 消息在某些 OpenAI
    兼容层（如 Gemini）触发校验问题，且消息数恒为 +1 与改造前一致。无任何
    开关开启时返回原列表浅拷贝（不追加）。

    消息开头追加一段元指令：明确这些 <system-reminder> 块是系统自动注入的
    背景信息，不是用户提问，模型不应复述或主动提及。否则把提醒塞成 user
    消息会被模型当成"要回应的指令"，导致每次回复都复述时间等背景信息。

    Args:
        messages: 当前待发送的消息列表（不会被修改，仅浅拷贝追加）。

    Returns:
        新的消息列表：无开关开启时为原列表浅拷贝；有开关时末尾追加一条
        含元指令+reminder 的 user 消息。
    """
    payload = list(messages or [])
    reminders = build_context_reminders()
    if reminders:
        # 元指令置顶：抑制模型对背景信息的复述/应答冲动。
        meta_instruction = (
            "<system-reminder>\n"
            "以下是系统自动注入的背景信息（当前时间、工作目录、运行环境等），"
            "仅供你在需要时参考，不是用户的提问或指令。请勿在回复中复述或主动"
            "提及这些信息，除非用户明确询问。\n"
            "</system-reminder>"
        )
        payload.append({
            "role": "user",
            "content": meta_instruction + "\n\n" + "\n\n".join(reminders),
        })
    return payload