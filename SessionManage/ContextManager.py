"""分层会话上下文：原始历史不变，模型只读取预算内的 active context。"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, replace
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
from typing import Any, Callable

try:
    import tiktoken
except ImportError:  # pragma: no cover - requirements 中包含，保留轻量降级
    tiktoken = None

from SessionManage.SessionStorage import (
    load_active_context,
    load_context_index,
    load_context_state,
    load_original_segment,
    save_context_artifacts,
    save_context_summary,
    save_original_segment,
)
from Common.debug_log import debug


# 上下文上限默认值（token）：ContextConfig 未显式指定 max_tokens 时的占位值。
# 同时作为"未显式指定"的哨兵——build() 检测到 max_tokens 仍等于该默认值时，
# 才按当前模型动态刷新；显式传入其它值（测试/CompactSession）则原样保留。
_DEFAULT_MAX_TOKENS = 400 * 1024


@dataclass(frozen=True)
class ContextConfig:
    max_tokens: int = _DEFAULT_MAX_TOKENS
    soft_ratio: float = 0.60
    hard_ratio: float = 0.80
    target_ratio: float = 0.55
    recent_turns: int = 8
    readback_segments: int = 2
    summary_chars: int = 2400

    @property
    def soft_tokens(self) -> int:
        return int(self.max_tokens * self.soft_ratio)

    @property
    def hard_tokens(self) -> int:
        return int(self.max_tokens * self.hard_ratio)

    @property
    def target_tokens(self) -> int:
        return int(self.max_tokens * self.target_ratio)


class ContextManager:
    """构建并持久化 active context。

    ``summarizer`` 可注入 LLM 摘要函数，签名为 ``fn(messages)``，返回字符串
    或包含 summary/keywords/entities 的字典。未注入或调用失败时使用确定性摘要。
    """

    INDEX_MARKER = "[CONTEXT_SEGMENT_INDEX]"

    def __init__(
        self,
        config: ContextConfig | None = None,
        summarizer: Callable[[list[dict]], str | dict] | None = None,
    ):
        self.config = config or ContextConfig()
        self.summarizer = summarizer
        self._encoding = None
        # 工具定义 token 数缓存：build 时由 _tool_tokens() 首次计算并缓存，
        # 避免每次 build 都读 Tools.json + 跑 tiktoken。None 表示尚未计算。
        self._cached_tool_tokens: int | None = None
        if tiktoken is not None:
            try:
                self._encoding = tiktoken.get_encoding("cl100k_base")
            except Exception:
                self._encoding = None

    def estimate_tokens(self, value: Any) -> int:
        """估算消息列表的输入 token，图片按像素面积 tile 公式估值。

        复用 Common.token_estimator.estimate_request_tokens，保证上下文预算
        裁剪与 LLM 出口拦截用同一套口径：文本走 tiktoken，图片走 tile 公式，
        不再把历史里的 image_path 当成 ``[image: x.png]`` 几字短文本漏算。
        单条消息/非列表入参退化为纯文本序列化估算。
        """
        from Common.token_estimator import estimate_request_tokens

        if isinstance(value, list):
            return estimate_request_tokens(value, encoding=self._encoding)["input_tokens"]
        # 单条消息或其它形态：序列化为文本后用同一编码器估算。
        from Common.token_estimator import _get_encoding
        enc = _get_encoding(self._encoding)
        text = json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)
        if enc is not None:
            return len(enc.encode(text))
        return max(1, (len(text) + 2) // 3)

    def _tool_tokens(self) -> int:
        """当前工具定义的 token 数（每轮固定开销），首次计算后缓存复用。

        工具定义（tools）是每轮请求都携带的常量开销，不属于消息历史，因此
        不混入 estimate_tokens 参与消息裁剪的预算比较（避免改变 target_tokens
        语义、过度裁剪）。仅单独算出后加到最终上报的 active_tokens/raw_tokens，
        使 UI 上下文指标与"真实 prompt_tokens 含 tools"的口径对齐。

        通过 Get_Toolslist 读取 Tools.json（与 LoopTask 发送给 LLM 的工具同源），
        用 estimate_request_tokens 的 tool_tokens 分量估算。读不到或失败返回 0。
        """
        if self._cached_tool_tokens is None:
            try:
                from Tools.ToolsManager import Get_Toolslist
                from Common.token_estimator import estimate_request_tokens

                tools = Get_Toolslist() or []
                self._cached_tool_tokens = int(
                    estimate_request_tokens([], tools, encoding=self._encoding)["tool_tokens"]
                )
            except Exception:
                # 读不到工具定义时按 0 计，不影响 build 主流程，仅上下文指标不含 tools。
                self._cached_tool_tokens = 0
        return self._cached_tool_tokens

    @staticmethod
    def normalize_messages(history: list[dict]) -> tuple[list[dict], list[str]]:
        normalized: list[dict] = []
        warnings: list[str] = []
        known_calls: set[str] = set()
        for sequence, raw in enumerate(history or []):
            if not isinstance(raw, dict):
                warnings.append(f"message[{sequence}] 不是对象，已跳过")
                continue
            role = str(raw.get("role") or "").strip()
            if role not in {"system", "user", "assistant", "tool"}:
                warnings.append(f"message[{sequence}] role={role!r} 无效，已跳过")
                continue
            message = deepcopy(raw)
            message["role"] = role
            if "content" not in message:
                message["content"] = ""
            if role == "assistant" and message.get("tool_calls"):
                calls = []
                for call_number, raw_call in enumerate(message["tool_calls"]):
                    if not isinstance(raw_call, dict):
                        continue
                    call = deepcopy(raw_call)
                    call_id = str(call.get("id") or f"call_{sequence}_{call_number}")
                    call["id"] = call_id
                    call.setdefault("type", "function")
                    function = call.get("function")
                    if not isinstance(function, dict):
                        function = {"name": "unknown", "arguments": ""}
                    function.setdefault("name", "unknown")
                    function.setdefault("arguments", "")
                    call["function"] = function
                    known_calls.add(call_id)
                    calls.append(call)
                message["tool_calls"] = calls
            if role == "tool":
                call_id = str(message.get("tool_call_id") or "")
                if not call_id:
                    warnings.append(f"message[{sequence}] tool_call_id 缺失")
                elif call_id not in known_calls:
                    warnings.append(
                        f"message[{sequence}] 引用了未知 tool_call_id={call_id}"
                    )
            normalized.append(message)
        return normalized, warnings

    @staticmethod
    def strip_orphan_tool_messages(messages: list[dict]) -> tuple[list[dict], list[str]]:
        """移除所有破坏 tool_call / tool 消息配对结构的条目。

        触发条件（任一即丢弃）：
          - assistant 消息含 tool_calls，但其 id 在本轮历史中**没有对应的
            role=tool 消息**（GMICloud/Claude 后端要求 1:1 配对，少一条就 2013）；
          - role=tool 消息引用的 tool_call_id **在历史中找不到对应 assistant
            tool_calls 条目**；
          - 连续出现 tool 消息但中间**插入了非 tool 消息**（user/system/assistant），
            把这种"半截 turn"全部清理掉，避免 2013。
          - assistant 带 tool_calls 但整段后面**没有紧跟任何 tool 消息**就接
            到了 user（本次 trace 的根因形态）。

        Returns:
            (cleaned, dropped_warnings) —— 清洗后的消息 + 被丢弃的诊断信息。
        """
        if not messages:
            return messages, []

        # 第一遍：建立 known_calls（assistant.tool_calls 所有 id）
        known_calls: set[str] = set()
        for message in messages:
            if not isinstance(message, dict):
                continue
            if message.get("role") != "assistant":
                continue
            for call in (message.get("tool_calls") or []):
                if isinstance(call, dict) and call.get("id"):
                    known_calls.add(str(call.get("id")))

        # 第二遍：把"半截 turn"（assistant 带了 tool_calls 但没紧跟完整 tool 集合）
        # 整段从 messages 里切掉。这是最常见的破洞来源。
        cleaned: list[dict] = []
        dropped: list[str] = []
        index = 0
        while index < len(messages):
            message = messages[index]
            if not isinstance(message, dict):
                cleaned.append(message)
                index += 1
                continue
            role = message.get("role")
            if role != "assistant" or not message.get("tool_calls"):
                # 非 assistant-with-tools：原样放行（tool 消息的 orphan 校验在末尾做）
                cleaned.append(message)
                index += 1
                continue
            # 取出 assistant 的所有 call_id，按顺序
            call_ids: list[str] = []
            for call in (message.get("tool_calls") or []):
                if isinstance(call, dict) and call.get("id"):
                    call_ids.append(str(call.get("id")))
            # 找紧跟其后的连续 tool 消息
            tool_index = index + 1
            matched_tool_ids: set[str] = set()
            while tool_index < len(messages):
                next_msg = messages[tool_index]
                if not isinstance(next_msg, dict) or next_msg.get("role") != "tool":
                    break
                tool_id = str(next_msg.get("tool_call_id") or "")
                if tool_id in call_ids:
                    matched_tool_ids.add(tool_id)
                tool_index += 1
            if len(matched_tool_ids) == len(call_ids):
                # 完整配对：全部放行
                for k in range(index, tool_index):
                    cleaned.append(messages[k])
            else:
                # 半截 turn：整段丢弃，记诊断
                missing = [cid for cid in call_ids if cid not in matched_tool_ids]
                dropped.append(
                    f"半截 turn 已丢弃: assistant.tool_calls={call_ids} "
                    f"实际匹配到 {sorted(matched_tool_ids)}，缺失 {missing}（位置 {index}-{tool_index - 1}）"
                )
            index = tool_index

        # 第三遍：把 orphan role=tool（tool_call_id 在历史中找不到）也清掉
        # 重新建立 known_calls（因为可能删了一些 assistant）
        final_cleaned: list[dict] = []
        known_calls = set()
        for message in cleaned:
            if not isinstance(message, dict):
                final_cleaned.append(message)
                continue
            if message.get("role") == "assistant":
                for call in (message.get("tool_calls") or []):
                    if isinstance(call, dict) and call.get("id"):
                        known_calls.add(str(call.get("id")))
        for message in cleaned:
            if (
                isinstance(message, dict)
                and message.get("role") == "tool"
                and str(message.get("tool_call_id") or "") not in known_calls
            ):
                dropped.append(
                    f"orphan tool 消息已丢弃: tool_call_id={message.get('tool_call_id')!r}"
                )
                continue
            final_cleaned.append(message)

        return final_cleaned, dropped

    @staticmethod
    def _groups(messages: list[dict]) -> list[tuple[int, int, list[dict]]]:
        """按完整 turn 分组，assistant tool_calls 与所有结果不会被拆开。"""
        groups: list[tuple[int, int, list[dict]]] = []
        start = 0
        for index, message in enumerate(messages):
            if index and message.get("role") in {"system", "user"}:
                groups.append((start, index - 1, messages[start:index]))
                start = index
        if messages:
            groups.append((start, len(messages) - 1, messages[start:]))
        return groups

    @staticmethod
    def _content_text(message: dict) -> str:
        content = message.get("content", "")
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            parts = []
            for item in content:
                if isinstance(item, dict):
                    item_type = str(item.get("type") or "")
                    if item_type == "image_path":
                        path = str(item.get("path") or "")
                        name = Path(path).name if path else "image"
                        parts.append(f"[image: {name}]")
                    elif item_type == "image_url":
                        parts.append("[image]")
                    else:
                        parts.append(
                            str(item.get("text") or item.get("content") or "")
                        )
                else:
                    parts.append(str(item))
            return "\n".join(part for part in parts if part)
        return json.dumps(content, ensure_ascii=False, default=str)

    def _deterministic_summary(self, messages: list[dict]) -> dict:
        lines = []
        for message in messages:
            text = self._content_text(message).strip()
            if text:
                lines.append(f"{message.get('role')}: {text}")
            for call in message.get("tool_calls") or []:
                function = call.get("function") or {}
                lines.append(
                    f"tool_call: {function.get('name')} {function.get('arguments')}"
                )
        full_text = "\n".join(lines)
        limit = self.config.summary_chars
        if len(full_text) > limit:
            front = int(limit * 0.65)
            full_text = full_text[:front] + "\n…[中间原文已索引]…\n" + full_text[-(limit-front):]
        return {
            "summary": full_text or "（该段没有可显示的文本内容）",
            "keywords": self._keywords(full_text),
            "entities": self._entities(full_text),
        }

    @staticmethod
    def _keywords(text: str) -> list[str]:
        words = re.findall(r"[A-Za-z_][A-Za-z0-9_.-]{2,}|[\u4e00-\u9fff]{2,8}", text)
        ignored = {"assistant", "system", "user", "tool", "content", "message"}
        counts: dict[str, int] = {}
        for word in words:
            key = word.lower()
            if key not in ignored:
                counts[key] = counts.get(key, 0) + 1
        return sorted(counts, key=lambda item: (-counts[item], item))[:24]

    @staticmethod
    def _entities(text: str) -> list[str]:
        patterns = [
            r"(?:[A-Za-z]:[\\/]|\.{0,2}[\\/])[\w .\-/\\]+",
            r"\b[\w.-]+\.(?:py|json|yaml|yml|md|txt|toml|ps1|bat)\b",
            r"`([^`\n]+)`",
        ]
        found: list[str] = []
        for pattern in patterns:
            for match in re.findall(pattern, text):
                value = match if isinstance(match, str) else match[0]
                value = value.strip().rstrip(".,;:)")
                if value and value not in found:
                    found.append(value)
        return found[:24]

    def _summarize(self, messages: list[dict]) -> tuple[dict, bool]:
        if self.summarizer is None:
            return self._deterministic_summary(messages), False
        try:
            value = self.summarizer(deepcopy(messages))
            if isinstance(value, str) and value.strip():
                return {
                    "summary": value.strip(),
                    "keywords": self._keywords(value),
                    "entities": self._entities(value),
                }, False
            if isinstance(value, dict) and str(value.get("summary") or "").strip():
                summary = str(value["summary"]).strip()
                return {
                    "summary": summary,
                    "keywords": list(value.get("keywords") or self._keywords(summary))[:24],
                    "entities": list(value.get("entities") or self._entities(summary))[:24],
                }, False
            raise ValueError("摘要函数返回值无效")
        except Exception as exc:
            debug(f"上下文摘要失败，使用确定性降级: {exc}", "warning")
            return self._deterministic_summary(messages), True

    @staticmethod
    def _history_hash(messages: list[dict]) -> str:
        payload = json.dumps(
            messages, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def _segment_entry(
        self,
        session_id: str,
        start: int,
        end: int,
        messages: list[dict],
        existing: dict[str, dict],
    ) -> tuple[dict, bool]:
        checksum = self._history_hash(messages)
        segment_id = f"seg_{start:06d}_{end:06d}_{checksum[:12]}"
        if segment_id in existing:
            return existing[segment_id], False
        path = save_original_segment(session_id, segment_id, messages)
        summary, degraded = self._summarize(messages)
        entry = {
            "segment_id": segment_id,
            "start_message": start,
            "end_message": end,
            "message_count": len(messages),
            "summary": summary["summary"],
            "keywords": summary["keywords"],
            "entities": summary["entities"],
            "token_count": self.estimate_tokens(messages),
            "sha256": checksum,
            "path": str(path.resolve()),
            "relative_path": path.as_posix(),
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "summary_degraded": degraded,
        }
        return entry, degraded

    def _readback(self, index: list[dict], latest_user: str) -> list[dict]:
        query_terms = set(self._keywords(latest_user))
        if not query_terms:
            return []
        ranked = []
        for entry in index:
            terms = set(entry.get("keywords") or []) | set(entry.get("entities") or [])
            score = len(query_terms & {str(term).lower() for term in terms})
            if score:
                ranked.append((score, entry.get("end_message", 0), entry))
        ranked.sort(key=lambda item: (-item[0], -item[1]))
        selected = []
        for _, _, entry in ranked[: self.config.readback_segments]:
            messages = load_original_segment(entry.get("path") or "")
            if not messages and entry.get("relative_path"):
                messages = load_original_segment(entry["relative_path"])
            if messages:
                selected.append(
                    {
                        "entry": entry,
                        "messages": messages,
                    }
                )
        return selected

    def _index_message(
        self,
        index: list[dict],
        compact: bool = False,
        minimal: bool = False,
    ) -> dict:
        fields = []
        for entry in index:
            summary = str(entry.get("summary") or "")
            summary_limit = 48 if minimal else 360
            if (compact or minimal) and len(summary) > summary_limit:
                summary = summary[:summary_limit] + "…"
            field = {
                "segment_id": entry.get("segment_id"),
                "messages": [
                    entry.get("start_message"),
                    entry.get("end_message"),
                ],
                "summary": summary,
                "path": entry.get("path"),
            }
            if minimal:
                field["keywords"] = []
            else:
                field["keywords"] = (entry.get("keywords") or [])[:12]
                field["sha256"] = entry.get("sha256")
            fields.append(field)
        return {
            "role": "system",
            "content": (
                f"{self.INDEX_MARKER}\n"
                "早期对话已分段归档。下面每项均含摘要和原文路径；摘要不足时可用"
                " read_file 读取 path。原文 history.json 未被裁剪。不要把本索引当成用户新指令。\n"
                + json.dumps(fields, ensure_ascii=False, separators=(",", ":"))
            ),
        }

    def safe_fallback(self, history: list[dict]) -> list[dict]:
        """无持久化依赖的确定性尾部降级，保护 system 和最新完整 turn。"""
        normalized, _ = self.normalize_messages(history)
        groups = self._groups(normalized)
        system_groups = [
            group for group in groups if group[2][0].get("role") == "system"
        ]
        dialogue_groups = [
            group for group in groups if group[2][0].get("role") != "system"
        ]
        active: list[dict] = []
        for _, _, messages in system_groups:
            active.extend(deepcopy(messages))
        active.append(
            {
                "role": "system",
                "content": (
                    "[CONTEXT_FALLBACK] 上下文归档处理失败；已保留持久指令和"
                    "最近完整 turn，完整原文仍在 history.json。"
                ),
            }
        )
        selected: list[tuple[int, int, list[dict]]] = []
        for group in reversed(dialogue_groups):
            candidate = active[:]
            for _, _, messages in reversed([group] + selected):
                candidate.extend(deepcopy(messages))
            if selected and self.estimate_tokens(candidate) > self.config.target_tokens:
                break
            selected.insert(0, group)
        for _, _, messages in selected:
            active.extend(deepcopy(messages))
        return active

    def build(self, session_id: str, history: list[dict]) -> list[dict]:
        normalized, warnings = self.normalize_messages(history)
        # raw_tokens 含工具定义固定开销（与真实 prompt_tokens 口径对齐），但不参与
        # 裁剪循环；含 tools 后软/硬阈值会更早进入压缩模式，属期望的更保守行为。
        raw_tokens = self.estimate_tokens(normalized) + self._tool_tokens()
        history_hash = self._history_hash(normalized)
        # 按当前选中模型动态刷新 max_tokens，使裁剪预算与 UI 上限跟随模型而非写死。
        # 不改 self.config：CompactSession 会临时替换 self.config 后在 finally 恢复，
        # 这里用局部 resolved_config 计算，避免与它的临时替换相互干扰。
        # 仅当 max_tokens 仍是默认哨兵值时才刷新：显式传入其它值（测试/CompactSession
        # 的特殊 config）原样保留，不被真实模型值覆盖。
        # 延迟导入 LLM_Com，规避该模块顶层依赖（openai 等）在测试/裁剪场景下的导入成本。
        if self.config.max_tokens == _DEFAULT_MAX_TOKENS:
            from LLM.LLM_Com import get_current_context_limit
            resolved_max = get_current_context_limit()
            resolved_config = replace(self.config, max_tokens=resolved_max)
        else:
            resolved_config = self.config
        config_state = {
            "max_tokens": resolved_config.max_tokens,
            "soft_ratio": resolved_config.soft_ratio,
            "hard_ratio": resolved_config.hard_ratio,
            "target_ratio": resolved_config.target_ratio,
            "recent_turns": resolved_config.recent_turns,
            "readback_segments": resolved_config.readback_segments,
            "summary_chars": resolved_config.summary_chars,
        }
        previous_state = load_context_state(session_id)
        cached_context = load_active_context(session_id)
        if (
            cached_context is not None
            and previous_state.get("history_sha256") == history_hash
            and previous_state.get("config") == config_state
        ):
            return cached_context
        groups = self._groups(normalized)
        system_groups = [group for group in groups if group[2][0].get("role") == "system"]
        dialogue_groups = [
            group for group in groups if group[2][0].get("role") != "system"
        ]

        mode = "normal"
        if raw_tokens >= resolved_config.hard_tokens:
            mode = "strong"
        elif raw_tokens >= resolved_config.soft_tokens:
            mode = "soft"

        # 软阈值前只分出超过近期窗口的已完成 turn；阈值后进一步缩短原文尾部。
        keep_turns = resolved_config.recent_turns
        if mode == "soft":
            keep_turns = max(4, resolved_config.recent_turns // 2)
        elif mode == "strong":
            keep_turns = 2
        split = max(0, len(dialogue_groups) - keep_turns)
        old_groups = dialogue_groups[:split]
        recent_groups = dialogue_groups[split:]

        existing_list = load_context_index(session_id)
        existing = {
            str(entry.get("segment_id")): entry
            for entry in existing_list
            if isinstance(entry, dict) and entry.get("segment_id")
        }
        index: list[dict] = []
        degraded = False
        for start, end, messages in old_groups:
            entry, failed = self._segment_entry(
                session_id, start, end, messages, existing
            )
            index.append(entry)
            degraded = degraded or failed

        latest_user = ""
        for message in reversed(normalized):
            if message.get("role") == "user":
                latest_user = self._content_text(message)
                break
        minimal_index = False
        allow_readback = True

        def compose_active() -> tuple[list[dict], list[dict]]:
            matched = self._readback(index, latest_user) if allow_readback else []
            result: list[dict] = []
            for _, _, messages in system_groups:
                result.extend(deepcopy(messages))
            if index:
                result.append(
                    self._index_message(
                        index,
                        compact=mode == "strong",
                        minimal=minimal_index,
                    )
                )
            for item in sorted(
                matched, key=lambda value: value["entry"]["start_message"]
            ):
                result.append(
                    {
                        "role": "system",
                        "content": (
                            f"[CONTEXT_READBACK segment_id={item['entry']['segment_id']}] "
                            "以下是命中的早期原文，保持其原始消息顺序。"
                        ),
                    }
                )
                result.extend(deepcopy(item["messages"]))
            for _, _, messages in recent_groups:
                result.extend(deepcopy(messages))
            return result, matched

        active, readback = compose_active()
        # 按完整 turn 从旧到新裁剪近期区，永远保留 system、索引和最新 turn。
        while self.estimate_tokens(active) > resolved_config.target_tokens and len(recent_groups) > 1:
            start, end, messages = recent_groups.pop(0)
            entry, failed = self._segment_entry(
                session_id, start, end, messages, existing
            )
            index.append(entry)
            existing[entry["segment_id"]] = entry
            degraded = degraded or failed
            active, readback = compose_active()

        if self.estimate_tokens(active) > resolved_config.target_tokens and index:
            minimal_index = True
            active, readback = compose_active()
        if self.estimate_tokens(active) > resolved_config.target_tokens and readback:
            allow_readback = False
            active, readback = compose_active()

        # 最终 active_tokens 加上工具定义固定开销，与真实 prompt_tokens（含 tools）
        # 口径对齐，供 UI 上下文指标准确显示。裁剪循环用的是纯消息 estimate_tokens，
        # 此处仅给上报值补 tools，不影响裁剪语义。
        active_tokens = self.estimate_tokens(active) + self._tool_tokens()
        readback_ids = {item["entry"]["segment_id"] for item in readback}
        version = int(previous_state.get("version") or 0) + 1
        state = {
            "version": version,
            "updated_at": datetime.now().isoformat(timespec="milliseconds"),
            "history_sha256": history_hash,
            "raw_message_count": len(normalized),
            "active_message_count": len(active),
            "raw_tokens": raw_tokens,
            "active_tokens": active_tokens,
            "soft_tokens": resolved_config.soft_tokens,
            "hard_tokens": resolved_config.hard_tokens,
            "target_tokens": resolved_config.target_tokens,
            "config": config_state,
            "mode": mode,
            "summary_degraded": degraded,
            "validation_warnings": warnings,
            "segment_count": len(index),
            "readback_segments": sorted(readback_ids),
            "budget_exceeded": active_tokens > resolved_config.target_tokens,
        }
        save_context_artifacts(session_id, active, state, index)
        if index:
            save_context_summary(
                session_id,
                version,
                {
                    "version": version,
                    "history_sha256": state["history_sha256"],
                    "mode": mode,
                    "segments": index,
                },
            )
        debug(
            "上下文已更新: "
            f"session={session_id}, mode={mode}, raw={raw_tokens}, "
            f"active={active_tokens}, segments={len(index)}, "
            f"readback={len(readback)}, degraded={degraded}"
        )
        # 出口兜底：裁剪/重排后若仍有半截 turn 或 orphan tool 消息，发送前最后再清一次，
        # 避免上游返回 2013 (tool call result does not follow tool call) 拖死会话。
        active, orphan_warnings = self.strip_orphan_tool_messages(active)
        if orphan_warnings:
            debug(
                "ContextManager.build 出口兜底清理: "
                f"count={len(orphan_warnings)} sample={orphan_warnings[:3]}"
            )
            warnings = list(warnings) + orphan_warnings
            state["validation_warnings"] = warnings
            save_context_artifacts(session_id, active, state, index)
        return active
