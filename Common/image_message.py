"""本地图片路径识别与 OpenAI 多模态 content 展开。"""

from __future__ import annotations

import base64
import io
import json
import re
from pathlib import Path
from typing import Any

from Common.debug_log import debug
from Common.paths import get_user_cwd

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"}
MAX_IMAGE_BYTES = 8 * 1024 * 1024
MAX_IMAGE_EDGE = 2048

# 引号包裹路径，或 Windows/相对裸路径。
_QUOTED_PATH = re.compile(
    r'''(?P<q>["'])(?P<path>(?:(?!\1).)+?\.(?:png|jpe?g|gif|webp|bmp))\1''',
    re.IGNORECASE,
)
_BARE_PATH = re.compile(
    r'(?P<path>(?:[A-Za-z]:[\\/]|\\\\|\.?[\\/])[^\s"\'<>|*?]+\.(?:png|jpe?g|gif|webp|bmp))',
    re.IGNORECASE,
)


def is_image_path(path: str | Path) -> bool:
    try:
        return Path(path).suffix.lower() in IMAGE_EXTENSIONS
    except (TypeError, ValueError, OSError):
        return False


def resolve_existing_image(path: str | Path) -> Path | None:
    try:
        candidate = Path(str(path).strip().strip("\"'")).expanduser()
        if not candidate.is_absolute():
            candidate = (get_user_cwd() / candidate).resolve()
        else:
            candidate = candidate.resolve()
    except (OSError, RuntimeError, ValueError):
        return None
    if candidate.is_file() and is_image_path(candidate):
        return candidate
    return None


def extract_image_paths(text: str) -> tuple[str, list[str]]:
    """从用户输入中提取存在的图片路径，返回 (清理后文本, 绝对路径列表)。"""
    if not text:
        return "", []

    found: list[str] = []
    spans: list[tuple[int, int]] = []

    for match in _QUOTED_PATH.finditer(text):
        resolved = resolve_existing_image(match.group("path"))
        if resolved is None:
            continue
        path_text = str(resolved)
        if path_text not in found:
            found.append(path_text)
        spans.append(match.span())

    for match in _BARE_PATH.finditer(text):
        start, end = match.span()
        if any(start >= s and end <= e for s, e in spans):
            continue
        resolved = resolve_existing_image(match.group("path"))
        if resolved is None:
            continue
        path_text = str(resolved)
        if path_text not in found:
            found.append(path_text)
        spans.append((start, end))

    if not spans:
        return text.strip(), []

    spans.sort()
    pieces: list[str] = []
    cursor = 0
    for start, end in spans:
        pieces.append(text[cursor:start])
        cursor = end
    pieces.append(text[cursor:])
    cleaned = re.sub(r"[ \t]{2,}", " ", "".join(pieces))
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    return cleaned, found


def normalize_user_prompt(prompt: Any) -> tuple[str, list[str]]:
    """将 str | dict 形式的用户提示统一为 (text, images)。"""
    if isinstance(prompt, dict):
        text = str(prompt.get("text") or prompt.get("message") or "")
        images = [
            str(item)
            for item in (prompt.get("images") or [])
            if item
        ]
        return text, images
    return str(prompt or ""), []


def build_user_content(text: str, images: list[str] | None = None) -> str | list[dict]:
    """构造写入历史的 user content：有图时用 text + image_path 列表。"""
    image_paths: list[str] = []
    for item in images or []:
        resolved = resolve_existing_image(item)
        if resolved is not None:
            path_text = str(resolved)
            if path_text not in image_paths:
                image_paths.append(path_text)
    text = (text or "").strip()
    if not image_paths:
        return text
    parts: list[dict] = []
    if text:
        parts.append({"type": "text", "text": text})
    for path in image_paths:
        parts.append({"type": "image_path", "path": path})
    return parts


def content_plain_text(content: Any) -> str:
    """从 str / 多模态 content 中提取纯文本（标题生成等用）。"""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if not isinstance(item, dict):
                parts.append(str(item))
                continue
            item_type = str(item.get("type") or "")
            if item_type == "text":
                parts.append(str(item.get("text") or ""))
            elif item_type == "image_path":
                path = Path(str(item.get("path") or ""))
                parts.append(f"[image: {path.name}]")
            elif item_type == "image_url":
                parts.append("[image]")
            else:
                parts.append(str(item.get("text") or item.get("content") or ""))
        return "\n".join(part for part in parts if part).strip()
    return str(content)


def _mime_for_path(path: Path) -> str:
    mapping = {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".gif": "image/gif",
        ".webp": "image/webp",
        ".bmp": "image/bmp",
    }
    return mapping.get(path.suffix.lower(), "application/octet-stream")


def image_file_to_data_url(path: str | Path) -> str:
    """读取本地图片，必要时缩放，返回 data URI。"""
    file_path = resolve_existing_image(path)
    if file_path is None:
        raise FileNotFoundError(f"图片不存在: {path}")

    raw = file_path.read_bytes()
    mime = _mime_for_path(file_path)

    try:
        from PIL import Image
    except ImportError:
        if len(raw) > MAX_IMAGE_BYTES:
            raise ValueError(f"图片过大（>{MAX_IMAGE_BYTES} 字节）且缺少 Pillow 无法压缩")
        encoded = base64.b64encode(raw).decode("ascii")
        return f"data:{mime};base64,{encoded}"

    with Image.open(io.BytesIO(raw)) as image:
        image.load()
        if image.mode not in {"RGB", "RGBA"}:
            image = image.convert("RGBA" if "A" in image.getbands() else "RGB")
        width, height = image.size
        longest = max(width, height)
        if longest > MAX_IMAGE_EDGE:
            scale = MAX_IMAGE_EDGE / float(longest)
            image = image.resize(
                (max(1, int(width * scale)), max(1, int(height * scale))),
                Image.Resampling.LANCZOS,
            )
        buffer = io.BytesIO()
        save_format = "JPEG" if image.mode == "RGB" else "PNG"
        if save_format == "JPEG":
            image.save(buffer, format=save_format, quality=85, optimize=True)
            mime = "image/jpeg"
        else:
            image.save(buffer, format=save_format, optimize=True)
            mime = "image/png"
        data = buffer.getvalue()

    if len(data) > MAX_IMAGE_BYTES:
        raise ValueError(f"图片压缩后仍超过 {MAX_IMAGE_BYTES} 字节: {file_path}")
    encoded = base64.b64encode(data).decode("ascii")
    return f"data:{mime};base64,{encoded}"


def current_model_supports_vision(config: dict | None = None) -> bool:
    if not isinstance(config, dict):
        try:
            config = json.loads(
                Path("config/config.json").read_text(encoding="utf-8")
            )
        except (OSError, json.JSONDecodeError, TypeError):
            return False
    selected = str(config.get("model_select") or "")
    entry = config.get(selected) if selected else None
    if not isinstance(entry, dict):
        return False
    caps = entry.get("capabilities")
    if isinstance(caps, dict):
        return bool(caps.get("vision"))
    return False


def inject_ephemeral_images(
    messages: list[dict] | None,
    image_paths: list[str] | None,
) -> list[dict]:
    """把临时图片（截图等用完即弃的图片）注入到消息列表，供本轮请求发送。

    不写磁盘、不污染会话历史：调用方拿到的是新 list，原 active_context 不变。
    图片合并到最后一条 user 消息的 content 里，而非新增一条 user 消息——
    避免连续同 role（user）消息在某些 OpenAI 兼容层（如 Gemini）触发校验失败，
    也与 inject_context_reminders 的"单条 user 合并"约定一致。

    注入形态为 {"type": "image_path", "path": ...}，与历史中用户图片一致，
    由 expand_messages_for_llm 统一展开为 data URI，无需重复实现展开逻辑。

    Args:
        messages: 当前 active_context 消息列表（不会被修改）。
        image_paths: 本轮待发送的临时图片绝对路径列表。

    Returns:
        新的消息列表（浅拷贝 + 末尾 user 消息 content 规范化追加图片）。
    """
    # 过滤出真实存在的图片路径，避免注入无效路径导致展开阶段报错。
    resolved: list[str] = []
    for item in image_paths or []:
        resolved_path = resolve_existing_image(item)
        if resolved_path is not None:
            path_text = str(resolved_path)
            if path_text not in resolved:
                resolved.append(path_text)
    if not resolved:
        return list(messages or [])

    payload = list(messages or [])
    if not payload:
        # 无任何消息时新建一条 user 消息承载图片。
        payload.append(
            {
                "role": "user",
                "content": [
                    {"type": "image_path", "path": path} for path in resolved
                ],
            }
        )
        return payload

    # 浅拷贝每条消息，定位最后一条 user 消息追加图片，不动其它消息。
    new_messages = [dict(msg) if isinstance(msg, dict) else msg for msg in payload]
    last_user_index = None
    for index in range(len(new_messages) - 1, -1, -1):
        msg = new_messages[index]
        if isinstance(msg, dict) and msg.get("role") == "user":
            last_user_index = index
            break

    image_parts = [{"type": "image_path", "path": path} for path in resolved]
    if last_user_index is None:
        # 没有 user 消息时新增一条 user 消息承载图片（保持末尾追加语义）。
        new_messages.append({"role": "user", "content": image_parts})
        return new_messages

    target = new_messages[last_user_index]
    content = target.get("content")
    # 把 content 规范成 list 形态再追加图片，保留原有文本/图片部分。
    if isinstance(content, str):
        parts: list[dict] = []
        if content:
            parts.append({"type": "text", "text": content})
        parts.extend(image_parts)
        target["content"] = parts
    elif isinstance(content, list):
        target["content"] = list(content) + image_parts
    else:
        # content 为 None 或其它异常形态时，直接用图片列表兜底。
        target["content"] = image_parts
    return new_messages


def expand_messages_for_llm(
    messages: list | None,
    *,
    supports_vision: bool,
) -> list:
    """将历史中的 image_path 展开为 image_url data URI；无视觉能力则降级为文本。"""
    expanded: list[dict] = []
    for raw in messages or []:
        if not isinstance(raw, dict):
            continue
        message = dict(raw)
        content = message.get("content")
        if not isinstance(content, list):
            expanded.append(message)
            continue

        new_parts: list[dict] = []
        dropped_images: list[str] = []
        for part in content:
            if not isinstance(part, dict):
                new_parts.append({"type": "text", "text": str(part)})
                continue
            part_type = str(part.get("type") or "")
            if part_type == "image_path":
                path = str(part.get("path") or "")
                name = Path(path).name or path
                if not supports_vision:
                    dropped_images.append(name)
                    continue
                try:
                    data_url = image_file_to_data_url(path)
                    new_parts.append(
                        {
                            "type": "image_url",
                            "image_url": {"url": data_url},
                        }
                    )
                except Exception as exc:
                    debug(f"图片展开失败: {path}: {exc}", "warning")
                    new_parts.append(
                        {
                            "type": "text",
                            "text": f"[图片读取失败: {name}]",
                        }
                    )
            elif part_type == "image_url":
                if supports_vision:
                    new_parts.append(part)
                else:
                    dropped_images.append("image")
            elif part_type == "text":
                text = str(part.get("text") or "")
                if text:
                    new_parts.append({"type": "text", "text": text})
            else:
                # 保留未知结构，避免丢数据。
                new_parts.append(part)

        if dropped_images:
            names = ", ".join(dropped_images)
            new_parts.append(
                {
                    "type": "text",
                    "text": (
                        f"[系统提示: 当前模型不支持视觉，已忽略图片: {names}]"
                    ),
                }
            )

        if not new_parts:
            message["content"] = ""
        elif len(new_parts) == 1 and new_parts[0].get("type") == "text":
            message["content"] = new_parts[0].get("text") or ""
        else:
            message["content"] = new_parts
        expanded.append(message)
    return sanitize_messages_for_api(expanded)


def _merge_contents(content1, content2) -> str | list[dict]:
    """合并两个 content 字段，支持 str、list[dict] 或混合形式"""
    def to_parts(val) -> list[dict]:
        if val is None:
            return []
        if isinstance(val, str):
            return [{"type": "text", "text": val}] if val.strip() else []
        if isinstance(val, list):
            parts = []
            for item in val:
                if isinstance(item, dict):
                    parts.append(item)
                else:
                    parts.append({"type": "text", "text": str(item)})
            return parts
        return [{"type": "text", "text": str(val)}]

    parts1 = to_parts(content1)
    parts2 = to_parts(content2)
    merged_parts = parts1 + parts2

    # 如果全是 text 部分，或者为空，可以退化为纯 string，提升兼容性和简洁度
    if not merged_parts:
        return ""
    if all(p.get("type") == "text" for p in merged_parts):
        return "\n\n".join(p["text"] for p in merged_parts if p.get("text"))
    return merged_parts


def sanitize_messages_for_api(messages: list) -> list:
    """净化消息列表，使其完全兼容 Gemini 等对协议要求极其严格的 LLM 兼容层：

    1. 确保只有一个 system 消息，且位于列表的最开头（index 0）。
       - 如果最开头有多个连续的 system 消息，合并为单个 system 消息。
       - 如果中间任何非开头位置存在 system 消息，将其转换为 user 角色并用 <system-reminder> 标记包裹。
    2. 深度合并连续的同角色（user 或 assistant）消息，保证角色严格轮替（交替）。
       - 连续的 tool 角色不合并，因为每条 tool 消息均需要对应其唯一的 tool_call_id。
    """
    if not messages:
        return []

    processed = []

    # 第一步：把非首位的 system 消息转成 user，并合并最开始的连续 system 消息
    first_system_content = None
    has_seen_non_system = False

    for raw in messages:
        if not isinstance(raw, dict):
            continue
        msg = dict(raw)
        role = msg.get("role")

        if role == "system":
            if not has_seen_non_system:
                # 收集最开始的连续 system 消息内容
                if first_system_content is None:
                    first_system_content = msg.get("content")
                else:
                    first_system_content = _merge_contents(first_system_content, msg.get("content"))
            else:
                # 中间穿插的 system 消息转换成 user，并用 system-reminder 包装
                msg["role"] = "user"
                content = msg.get("content")
                if isinstance(content, str):
                    msg["content"] = f"<system-reminder>\n{content}\n</system-reminder>"
                elif isinstance(content, list):
                    msg["content"] = [{"type": "text", "text": "<system-reminder>\n"}] + content + [{"type": "text", "text": "\n</system-reminder>"}]
                processed.append(msg)
        else:
            has_seen_non_system = True
            processed.append(msg)

    # 把合并后的唯一开头 system 消息放回首位
    if first_system_content is not None:
        processed.insert(0, {"role": "system", "content": first_system_content})

    # 第二步：合并连续的相同角色消息（目前仅对 user 和 assistant 执行深度合并，tool 和 system 保持原样）
    final_messages = []
    for msg in processed:
        if not final_messages:
            final_messages.append(msg)
            continue

        last_msg = final_messages[-1]
        last_role = last_msg.get("role")
        curr_role = msg.get("role")

        # 仅合并连续的 user 或连续的 assistant 消息
        if last_role == curr_role and curr_role in {"user", "assistant"}:
            # 合并 content
            merged_content = _merge_contents(last_msg.get("content"), msg.get("content"))
            last_msg["content"] = merged_content

            # 如果是 assistant 消息，合并 tool_calls 列表
            if curr_role == "assistant":
                tc1 = last_msg.get("tool_calls") or []
                tc2 = msg.get("tool_calls") or []
                if tc1 or tc2:
                    last_msg["tool_calls"] = list(tc1) + list(tc2)
        else:
            final_messages.append(msg)

    return final_messages
