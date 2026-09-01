"""统一的请求 token 估算入口。

ContextManager（预算裁剪）与 LLM_Com（出口拦截）共用本模块，避免各算各的、
图片处理不一致。核心修正：图片不再被当成短文本（``[image: x.png]``）或被错误
分词器当成 base64 文本虚高估算，而是按像素面积 tile 公式估值，贴近主流多模态
模型真实计费量级。

图片 token 估值公式（OpenAI vision 计费模型的简化版）：
    tiles = ceil(width / 512) * ceil(height / 512)
    image_tokens = 85 + tiles * 170

典型量级（缩放到 MAX_IMAGE_EDGE=2048 以内后）：
    512x512   ≈ 255
    1024x1024 ≈ 765
    2048x2048 ≈ 2805

注意：``image_file_to_data_url`` 在发送前会把图片缩放到 2048 边内，估值时必须
复刻同一缩放，否则估值与实际发送尺寸不符（如对一张 4000x4000 的原图估值会
偏高 4 倍）。本模块对任意输入尺寸先按 2048 上限缩放再套 tile 公式。
"""

from __future__ import annotations

import base64
import binascii
import io
import json
import re
from pathlib import Path
from typing import Any

from Common.paths import get_user_cwd

try:
    import tiktoken
except ImportError:  # pragma: no cover - requirements 含 tiktoken，保留轻量降级
    tiktoken = None

# 图片最长边上限，必须与 image_message.MAX_IMAGE_EDGE 保持一致。
# 发送时图片被缩到此边内，估值复刻同样缩放，保证两者对齐。
_MAX_IMAGE_EDGE = 2048

# 默认 tokenizer：gpt-4o 的 cl100k_base 系。各模型分词器不同，但用于"文本
# 部分的相对预算估算"足够稳定；图片部分用独立 tile 公式，不依赖分词器。
_DEFAULT_ENCODING_NAME = "cl100k_base"


def _get_encoding(encoding=None):
    """获取 tiktoken 编码器；显式传入优先，否则回退默认编码。

    tiktoken 不可用时返回 None，调用方按字符数降级估算文本 token。
    """
    if encoding is not None:
        return encoding
    if tiktoken is None:
        return None
    try:
        return tiktoken.get_encoding(_DEFAULT_ENCODING_NAME)
    except Exception:  # pragma: no cover - 极端情况降级
        return None


def _scale_to_max_edge(width: int, height: int, max_edge: int = _MAX_IMAGE_EDGE) -> tuple[int, int]:
    """按最长边上限等比缩放尺寸，返回缩放后的 (width, height)。

    与 image_message.image_file_to_data_url 的缩放逻辑一致：仅当最长边超过
    max_edge 时缩放，否则原样返回。保证估值尺寸 = 实际发送尺寸。
    """
    if width <= 0 or height <= 0:
        return 0, 0
    longest = max(width, height)
    if longest <= max_edge:
        return width, height
    scale = max_edge / float(longest)
    return max(1, int(width * scale)), max(1, int(height * scale))


def estimate_image_tokens_by_size(width: int, height: int) -> int:
    """按像素面积 tile 公式估算单张图片 token 数。

    先按 MAX_IMAGE_EDGE 缩放（对齐发送侧），再套 tiles = ceil(w/512)*ceil(h/512)、
    token = 85 + tiles*170。尺寸非法时返回 0。
    """
    if width <= 0 or height <= 0:
        return 0
    w, h = _scale_to_max_edge(width, height)
    import math
    tiles = math.ceil(w / 512) * math.ceil(h / 512)
    if tiles <= 0:
        tiles = 1
    return 85 + tiles * 170


def _read_image_size_pil(raw: bytes) -> tuple[int, int] | None:
    """用 PIL 从图片字节读 (width, height)；失败返回 None。"""
    try:
        from PIL import Image
    except ImportError:
        return None
    try:
        with Image.open(io.BytesIO(raw)) as image:
            image.load()
            return image.size
    except Exception:
        return None


def _parse_data_url(data_url: str) -> tuple[str, bytes] | None:
    """解析 data URI，返回 (mime, raw_bytes)；非法返回 None。"""
    match = re.match(r"data:([^;,]+)(?:;base64)?,(.+)", data_url, re.DOTALL)
    if not match:
        return None
    mime = match.group(1) or "application/octet-stream"
    encoded = match.group(2)
    try:
        raw = base64.b64decode(encoded)
    except (binascii.Error, ValueError):
        return None
    return mime, raw


def estimate_image_tokens(path_or_data_url: str) -> int:
    """估算单张图片 token：读取尺寸后按 tile 公式算。

    入参可为本地图片路径或 ``data:...;base64,...`` 形式的 data URI。
    读取失败（文件不存在/解码失败/PIL 缺失）时回退一个保守上限估值
    （MAX_IMAGE_EDGE 满尺寸 ≈ 2805），宁可高估也不漏算导致超限。
    """
    text = str(path_or_data_url or "")
    raw: bytes | None = None

    if text.startswith("data:"):
        parsed = _parse_data_url(text)
        if parsed is not None:
            raw = parsed[1]
    else:
        # 本地路径：解析为绝对路径读取（相对路径基于当前工作目录）。
        try:
            candidate = Path(text.strip().strip("\"'")).expanduser()
            if not candidate.is_absolute():
                candidate = (get_user_cwd() / candidate).resolve()
            else:
                candidate = candidate.resolve()
            if candidate.is_file():
                raw = candidate.read_bytes()
        except (OSError, RuntimeError, ValueError):
            raw = None

    if raw is None:
        # 读不到尺寸时按满尺寸保守估，避免漏算超限。
        return estimate_image_tokens_by_size(_MAX_IMAGE_EDGE, _MAX_IMAGE_EDGE)

    size = _read_image_size_pil(raw)
    if size is None:
        return estimate_image_tokens_by_size(_MAX_IMAGE_EDGE, _MAX_IMAGE_EDGE)
    return estimate_image_tokens_by_size(size[0], size[1])


def _extract_image_refs(content: Any) -> tuple[list[str], int]:
    """从消息 content 中提取图片引用，返回 (image_refs, image_count)。

    识别两类图片引用：
      - {"type": "image_path", "path": ...}：历史/active_context 中存的本地图径
      - {"type": "image_url", "image_url": {"url": ...}}：已展开的 data URI

    image_count 用于统计，image_refs 用于逐张估值（data URI 与 path 都能被
    estimate_image_tokens 处理）。
    """
    refs: list[str] = []
    if isinstance(content, str) or content is None:
        return refs, 0
    if not isinstance(content, list):
        return refs, 0
    for part in content:
        if not isinstance(part, dict):
            continue
        part_type = str(part.get("type") or "")
        if part_type == "image_path":
            path = str(part.get("path") or "")
            if path:
                refs.append(path)
        elif part_type == "image_url":
            url_obj = part.get("image_url")
            url = ""
            if isinstance(url_obj, dict):
                url = str(url_obj.get("url") or "")
            elif isinstance(url_obj, str):
                url = url_obj
            if url:
                refs.append(url)
    return refs, len(refs)


def estimate_request_tokens(
    messages: list | None,
    tools: list | None = None,
    encoding=None,
) -> dict:
    """估算一次 LLM 请求的输入 token 构成。

    文本部分用 tiktoken（与发送侧一致），图片部分用 tile 公式独立估值，
    两者相加为 input_tokens。返回结构：

        {
            "message_tokens": int,   # 消息文本部分 token（含图片占位的 JSON 结构）
            "tool_tokens": int,      # 工具定义 token
            "image_tokens": int,     # 图片 token（tile 公式）
            "image_count": int,      # 图片张数
            "input_tokens": int,     # message_tokens + tool_tokens + image_tokens
        }

    设计要点：图片的 JSON 结构（``{"type":"image_path","path":...}``）会被
    tiktoken 计入 message_tokens（几张图也就几十 token），而图片"内容"本身
    的开销通过 image_tokens 单独叠加，避免历史里 image_path 被当成几字短文本
    而漏算几十万 token。
    """
    enc = _get_encoding(encoding)

    def _encode_text(text: str) -> int:
        if not text:
            return 0
        if enc is not None:
            return len(enc.encode(text))
        # 无 tiktoken 时对中英文混合文本保守估计（约 3 字符/token）。
        return max(1, (len(text) + 2) // 3)

    # 消息整体序列化后用 tiktoken 计文本 token（含图片条目的 JSON 结构开销）。
    message_text = json.dumps(messages or [], ensure_ascii=False, separators=(",", ":"))
    message_tokens = _encode_text(message_text)

    # 工具定义纯文本，直接 tiktoken。
    tool_text = json.dumps(tools or [], ensure_ascii=False, separators=(",", ":"))
    tool_tokens = _encode_text(tool_text)

    # 图片逐张按 tile 公式估值，叠加到 input_tokens。
    image_tokens = 0
    image_count = 0
    for message in messages or []:
        if not isinstance(message, dict):
            continue
        refs, count = _extract_image_refs(message.get("content"))
        image_count += count
        for ref in refs:
            image_tokens += estimate_image_tokens(ref)

    return {
        "message_tokens": message_tokens,
        "tool_tokens": tool_tokens,
        "image_tokens": image_tokens,
        "image_count": image_count,
        "input_tokens": message_tokens + tool_tokens + image_tokens,
    }