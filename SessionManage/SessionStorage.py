"""会话文件布局、读写及旧数据迁移。"""

from __future__ import annotations

from datetime import datetime
import json
from pathlib import Path
import re
import shutil
from typing import Any

from Common.debug_log import debug


HISTORY_DIR = Path("history")
SESSION_INDEX_FILE = HISTORY_DIR / "sessions.json"
SESSION_MESSAGES_DIR = "session_messages"
TOOL_RESULTS_DIR = "tool_results"
HISTORY_MESSAGES_DIR = "history_messages"
HISTORY_FILE_NAME = "history.json"
MESSAGES_FILE_NAME = "messages.jsonl"
ACTIVE_CONTEXT_FILE_NAME = "active_context.json"
CONTEXT_STATE_FILE_NAME = "context_state.json"
CONTEXT_INDEX_FILE_NAME = "context_index.json"
TOKEN_USAGE_FILE_NAME = "token_usage.json"
ORIGINAL_SEGMENTS_DIR = "original_segments"
CONTEXT_SUMMARIES_DIR = "context_summaries"
# 每个会话目录自带的元数据文件：多开场景下各实例只写自己的 meta，永不冲突，
# 替代原来全局共享的 sessions.json 中央索引（Claude Code 式无锁隔离模型）。
META_FILE_NAME = "meta.json"


def _safe_component(value: str) -> str:
    component = re.sub(r"[^0-9A-Za-z_.-]+", "_", str(value)).strip("._")
    if not component:
        raise ValueError("会话或工具标识不能为空")
    return component


def session_root(session_id: str) -> Path:
    return HISTORY_DIR / _safe_component(session_id)


def session_history_path(session_id: str) -> Path:
    return session_root(session_id) / HISTORY_MESSAGES_DIR / HISTORY_FILE_NAME


def session_messages_path(session_id: str) -> Path:
    return session_root(session_id) / SESSION_MESSAGES_DIR / MESSAGES_FILE_NAME


def active_context_path(session_id: str) -> Path:
    return session_root(session_id) / HISTORY_MESSAGES_DIR / ACTIVE_CONTEXT_FILE_NAME


def context_state_path(session_id: str) -> Path:
    return session_root(session_id) / HISTORY_MESSAGES_DIR / CONTEXT_STATE_FILE_NAME


def context_index_path(session_id: str) -> Path:
    return session_root(session_id) / HISTORY_MESSAGES_DIR / CONTEXT_INDEX_FILE_NAME


def session_token_usage_path(session_id: str) -> Path:
    return session_root(session_id) / HISTORY_MESSAGES_DIR / TOKEN_USAGE_FILE_NAME


def original_segments_path(session_id: str) -> Path:
    return session_root(session_id) / HISTORY_MESSAGES_DIR / ORIGINAL_SEGMENTS_DIR


def context_summaries_path(session_id: str) -> Path:
    return session_root(session_id) / HISTORY_MESSAGES_DIR / CONTEXT_SUMMARIES_DIR


def tool_results_path(session_id: str) -> Path:
    return session_root(session_id) / TOOL_RESULTS_DIR


def legacy_history_path(session_id: str) -> Path:
    return HISTORY_DIR / f"SessionHisstory_{_safe_component(session_id)}.json"


def ensure_session_layout(session_id: str) -> Path:
    root = session_root(session_id)
    (root / SESSION_MESSAGES_DIR).mkdir(parents=True, exist_ok=True)
    (root / TOOL_RESULTS_DIR).mkdir(parents=True, exist_ok=True)
    (root / HISTORY_MESSAGES_DIR).mkdir(parents=True, exist_ok=True)
    original_segments_path(session_id).mkdir(parents=True, exist_ok=True)
    context_summaries_path(session_id).mkdir(parents=True, exist_ok=True)
    return root


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = path.with_suffix(path.suffix + ".tmp")
    with open(temporary_path, "w", encoding="utf-8") as file:
        json.dump(value, file, ensure_ascii=False, indent=4, default=str)
    temporary_path.replace(path)


def _read_json(path: Path, default: Any) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as file:
            return json.load(file)
    except (FileNotFoundError, OSError, json.JSONDecodeError) as exc:
        if not isinstance(exc, FileNotFoundError):
            debug(f"读取上下文文件失败: {path}: {exc}", "warning")
        return default


def session_meta_path(session_id: str) -> Path:
    return session_root(session_id) / META_FILE_NAME


def _normalize_meta(session_id: str, meta: dict) -> dict:
    """补全 meta 必备字段，保证列表展示与历史兼容字段齐全。"""
    normalized = dict(meta) if isinstance(meta, dict) else {}
    normalized["session_id"] = session_id
    normalized.setdefault("title", "未命名会话")
    normalized.setdefault("created_at", "")
    normalized.setdefault("file", session_history_path(session_id).as_posix())
    return normalized


def save_session_meta(session_id: str, meta: dict) -> Path:
    """原子写单个会话的 meta.json（复用 _write_json 的 temp+replace）。

    多实例并发时各写各自的 meta 文件，互不覆盖，天然无锁安全。
    """
    path = session_meta_path(session_id)
    _write_json(path, _normalize_meta(session_id, meta))
    return path


def load_session_meta(session_id: str) -> dict | None:
    value = _read_json(session_meta_path(session_id), None)
    if not isinstance(value, dict):
        return None
    return _normalize_meta(session_id, value)


def _created_at_from_session_id(session_id: str) -> str:
    """从 session_id（形如 20260729_153045_738）反推 created_at。

    解析失败返回空串，由调用方决定是否兜底。支持新旧两种格式（带/不带毫秒后缀）。
    """
    stem = _safe_component(session_id)
    head = stem.split("_", 2)  # [YYYYMMDD, HHMMSS, 毫秒(可选)]
    if len(head) < 2 or len(head[0]) != 8 or len(head[1]) != 6:
        return ""
    try:
        dt = datetime.strptime(head[0] + head[1], "%Y%m%d%H%M%S")
        return dt.strftime("%Y-%m-%d %H:%M:%S")
    except ValueError:
        return ""


def list_session_metas() -> list[dict]:
    """扫描 history/*/meta.json，返回全部会话元数据（按 created_at 降序）。

    只读兜底：目录存在但缺 meta.json 时，不落盘、仅临时从 session_id 推断
    created_at 与标题返回一条，保证列表不丢会话（迁移前的旧目录也能列出）。
    """
    HISTORY_DIR.mkdir(parents=True, exist_ok=True)
    metas: list[dict] = []
    for child in HISTORY_DIR.iterdir():
        if not child.is_dir():
            continue
        session_id = child.name
        meta = _read_json(child / META_FILE_NAME, None)
        if isinstance(meta, dict):
            metas.append(_normalize_meta(session_id, meta))
        else:
            # 缺 meta 的孤儿目录：临时兜底，不落盘（落盘交给迁移流程统一处理）。
            metas.append(
                _normalize_meta(
                    session_id,
                    {
                        "title": "未命名会话",
                        "created_at": _created_at_from_session_id(session_id),
                    },
                )
            )
    metas.sort(key=lambda m: str(m.get("created_at") or ""), reverse=True)
    return metas


def delete_session_meta(session_id: str) -> None:
    """显式删除单个会话 meta（delete_session_storage 已 rmtree 整目录顺带删除，此处仅表意）。"""
    try:
        session_meta_path(session_id).unlink(missing_ok=True)
    except OSError as exc:
        debug(f"删除会话 meta 失败: {session_id}: {exc}", "warning")


def save_context_artifacts(
    session_id: str,
    active_context: list[dict],
    state: dict,
    index: list[dict],
) -> None:
    """原子保存模型上下文、处理状态和段索引。"""
    ensure_session_layout(session_id)
    _write_json(active_context_path(session_id), active_context)
    _write_json(context_index_path(session_id), index)
    _write_json(context_state_path(session_id), state)


def load_active_context(session_id: str) -> list[dict] | None:
    value = _read_json(active_context_path(session_id), None)
    return value if isinstance(value, list) else None


def load_context_state(session_id: str) -> dict:
    value = _read_json(context_state_path(session_id), {})
    return value if isinstance(value, dict) else {}


def load_context_index(session_id: str) -> list[dict]:
    value = _read_json(context_index_path(session_id), [])
    return value if isinstance(value, list) else []


def load_session_token_usage(session_id: str) -> dict[str, int]:
    value = _read_json(session_token_usage_path(session_id), {})
    if not isinstance(value, dict):
        value = {}
    return {
        "input_tokens": int(value.get("input_tokens") or 0),
        "output_tokens": int(value.get("output_tokens") or 0),
        "total_tokens": int(value.get("total_tokens") or 0),
    }


def save_session_token_usage(session_id: str, usage: dict) -> None:
    ensure_session_layout(session_id)
    _write_json(
        session_token_usage_path(session_id),
        {
            "input_tokens": int(usage.get("input_tokens") or 0),
            "output_tokens": int(usage.get("output_tokens") or 0),
            "total_tokens": int(usage.get("total_tokens") or 0),
        },
    )


def add_session_token_usage(session_id: str, delta: dict) -> dict[str, int]:
    current = load_session_token_usage(session_id)
    for key in ("input_tokens", "output_tokens", "total_tokens"):
        try:
            current[key] += int(delta.get(key) or 0)
        except (TypeError, ValueError):
            pass
    save_session_token_usage(session_id, current)
    return current


def reset_session_token_usage(session_id: str) -> None:
    save_session_token_usage(
        session_id,
        {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0},
    )


def clear_context_artifacts(session_id: str) -> None:
    """删除 active context 缓存，下次请求时按历史重建。"""
    for path in (
        active_context_path(session_id),
        context_state_path(session_id),
        context_index_path(session_id),
    ):
        try:
            path.unlink(missing_ok=True)
        except OSError as exc:
            debug(f"清除上下文缓存失败: {path}: {exc}", "warning")


def save_original_segment(
    session_id: str,
    segment_id: str,
    messages: list[dict],
) -> Path:
    """以 JSONL 永久保存一个稳定的原文段；已存在的段不会被覆盖。"""
    path = original_segments_path(session_id) / f"{_safe_component(segment_id)}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        return path
    temporary_path = path.with_suffix(path.suffix + ".tmp")
    with open(temporary_path, "w", encoding="utf-8") as file:
        for message in messages:
            file.write(json.dumps(message, ensure_ascii=False, default=str) + "\n")
    temporary_path.replace(path)
    return path


def load_original_segment(path: str | Path) -> list[dict]:
    messages: list[dict] = []
    try:
        with open(path, "r", encoding="utf-8") as file:
            for line in file:
                value = json.loads(line)
                if isinstance(value, dict):
                    messages.append(value)
    except (OSError, json.JSONDecodeError) as exc:
        debug(f"读取原文段失败: {path}: {exc}", "warning")
    return messages


def save_context_summary(session_id: str, version: int, value: dict) -> Path:
    path = context_summaries_path(session_id) / f"summary_{version:06d}.json"
    _write_json(path, value)
    return path


def _sync_session_messages(session_id: str, history: list[dict]) -> None:
    """生成不含 tool 结果的会话消息 JSONL，方便 UI 或其他前端读取。"""
    path = session_messages_path(session_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = path.with_suffix(path.suffix + ".tmp")
    with open(temporary_path, "w", encoding="utf-8") as file:
        for sequence, message in enumerate(history):
            if not isinstance(message, dict) or message.get("role") == "tool":
                continue
            record = {
                "sequence": sequence,
                "role": message.get("role"),
                "content": message.get("content"),
            }
            if message.get("tool_calls"):
                record["tool_calls"] = message["tool_calls"]
            file.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
    temporary_path.replace(path)


def create_session_storage(session_id: str, history: list[dict]) -> Path:
    path = session_history_path(session_id)
    if path.exists() or legacy_history_path(session_id).exists():
        raise FileExistsError(path)
    ensure_session_layout(session_id)
    save_history(session_id, history)
    return path


def save_history(session_id: str, history: list[dict]) -> Path:
    if not isinstance(history, list):
        raise TypeError("会话历史必须是 list")
    ensure_session_layout(session_id)
    path = session_history_path(session_id)
    _write_json(path, history)
    _sync_session_messages(session_id, history)
    return path


def load_history(session_id: str) -> list[dict] | None:
    path = session_history_path(session_id)
    if not path.exists():
        legacy_path = legacy_history_path(session_id)
        if not legacy_path.exists():
            return None
        migrate_legacy_session(session_id, legacy_path)
    try:
        with open(path, "r", encoding="utf-8") as file:
            value = json.load(file)
        return value if isinstance(value, list) else None
    except (OSError, json.JSONDecodeError) as exc:
        debug(f"读取会话历史失败: {path}: {exc}", "error")
        return None


def save_tool_result(
    session_id: str,
    tool_call_id: str,
    tool_name: str,
    arguments: Any,
    result: Any,
    *,
    run_id: str | None = None,
) -> Path:
    directory = tool_results_path(session_id)
    directory.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    filename = (
        f"{timestamp}_{_safe_component(tool_name)}_"
        f"{_safe_component(tool_call_id)}.json"
    )
    path = directory / filename
    _write_json(
        path,
        {
            "session_id": session_id,
            "run_id": run_id,
            "tool_call_id": tool_call_id,
            "tool_name": tool_name,
            "arguments": arguments,
            "result": result,
            "created_at": datetime.now().isoformat(timespec="milliseconds"),
        },
    )
    return path


def _migrate_tool_results(session_id: str, history: list[dict]) -> None:
    """把旧历史中的 role=tool 消息拆分成独立结果文件。"""
    calls: dict[str, dict[str, Any]] = {}
    for message in history:
        if not isinstance(message, dict):
            continue
        for call in message.get("tool_calls") or []:
            if not isinstance(call, dict):
                continue
            call_id = str(call.get("id") or "")
            function = call.get("function") or {}
            if call_id:
                calls[call_id] = {
                    "name": function.get("name") or "unknown",
                    "arguments": function.get("arguments"),
                }

    directory = tool_results_path(session_id)
    directory.mkdir(parents=True, exist_ok=True)
    for sequence, message in enumerate(history):
        if not isinstance(message, dict) or message.get("role") != "tool":
            continue
        call_id = str(message.get("tool_call_id") or f"call_{sequence}")
        call = calls.get(call_id, {})
        content = message.get("content")
        try:
            decoded_content = json.loads(content) if isinstance(content, str) else content
        except json.JSONDecodeError:
            decoded_content = content
        filename = (
            f"migrated_{sequence:04d}_{_safe_component(call.get('name', 'unknown'))}_"
            f"{_safe_component(call_id)}.json"
        )
        _write_json(
            directory / filename,
            {
                "session_id": session_id,
                "run_id": None,
                "tool_call_id": call_id,
                "tool_name": call.get("name", "unknown"),
                "arguments": call.get("arguments"),
                "result": decoded_content,
                "migrated_from_history": True,
            },
        )


def migrate_legacy_session(
    session_id: str,
    source_path: Path | None = None,
) -> Path:
    source = source_path or legacy_history_path(session_id)
    destination = session_history_path(session_id)
    if destination.exists():
        return destination
    with open(source, "r", encoding="utf-8") as file:
        history = json.load(file)
    if not isinstance(history, list):
        raise ValueError(f"旧会话历史不是列表: {source}")
    save_history(session_id, history)
    _migrate_tool_results(session_id, history)
    source.unlink()
    debug(f"旧会话已迁移: {source} -> {destination}")
    return destination


def migrate_history_tree() -> tuple[int, list[dict]]:
    """迁移全部旧会话并把索引迁移到每会话 meta.json，返回迁移数量和索引。"""
    HISTORY_DIR.mkdir(parents=True, exist_ok=True)
    sessions: list[dict] = []
    if SESSION_INDEX_FILE.exists():
        try:
            with open(SESSION_INDEX_FILE, "r", encoding="utf-8") as file:
                value = json.load(file)
            if isinstance(value, list):
                sessions = value
        except (OSError, json.JSONDecodeError) as exc:
            debug(f"读取会话索引失败，停止迁移: {exc}", "error")
            return 0, []

    migrated = 0
    known_ids = {
        str(item.get("session_id"))
        for item in sessions
        if item.get("session_id")
    }
    for legacy_path in HISTORY_DIR.glob("SessionHisstory_*.json"):
        session_id = legacy_path.stem.removeprefix("SessionHisstory_")
        try:
            migrate_legacy_session(session_id, legacy_path)
            migrated += 1
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            debug(f"迁移旧会话失败: {legacy_path}: {exc}", "error")
            continue
        if session_id not in known_ids:
            sessions.append(
                {
                    "session_id": session_id,
                    "title": "未命名会话",
                    "created_at": "",
                }
            )
            known_ids.add(session_id)

    for item in sessions:
        session_id = item.get("session_id")
        if session_id:
            normalized_session_id = str(session_id)
            item["file"] = session_history_path(normalized_session_id).as_posix()
            migrated_results = tool_results_path(normalized_session_id).glob(
                "migrated_*.json"
            )
            if not any(migrated_results):
                history = load_history(normalized_session_id)
                if history:
                    _migrate_tool_results(normalized_session_id, history)
    # 旧中央索引 sessions.json 保留为备份不再写入；元数据改为每会话 meta.json。
    # 用 sessions 列表（含历史 entry + 迁移补录）为各目录补写 meta，孤儿目录也一并兜底。
    migrate_index_to_meta(sessions)
    return migrated, sessions


def migrate_index_to_meta(index: list[dict] | None = None) -> int:
    """把旧 sessions.json 索引迁移到每会话 meta.json（幂等）。

    - index 非空：仅当目标目录存在且缺 meta 时补写，已写则跳过。
    - 孤儿目录（index 未记录但目录存在、缺 meta）：从 session_id 推断 created_at 补写。
    多开场景下各实例并发补写不同会话的 meta，互不冲突。返回实际补写数量。
    """
    HISTORY_DIR.mkdir(parents=True, exist_ok=True)
    index_map: dict[str, dict] = {}
    if isinstance(index, list):
        for item in index:
            if isinstance(item, dict) and item.get("session_id"):
                index_map[str(item["session_id"])] = item

    written = 0
    for child in HISTORY_DIR.iterdir():
        if not child.is_dir():
            continue
        session_id = child.name
        meta_path = session_meta_path(session_id)
        if meta_path.exists():
            continue  # 幂等：已有 meta 不覆盖
        entry = index_map.get(session_id)
        if entry is None:
            # 孤儿目录：从 session_id 推断 created_at
            entry = {
                "title": "未命名会话",
                "created_at": _created_at_from_session_id(session_id),
            }
        else:
            # 复制一份，避免改动调用方传入的 index 对象
            entry = dict(entry)
            entry.setdefault("created_at", _created_at_from_session_id(session_id))
        try:
            save_session_meta(session_id, entry)
            written += 1
        except OSError as exc:
            debug(f"补写会话 meta 失败: {session_id}: {exc}", "warning")
    return written


def delete_session_storage(session_id: str) -> bool:
    try:
        root = session_root(session_id)
        if root.exists():
            shutil.rmtree(root)
        legacy_path = legacy_history_path(session_id)
        if legacy_path.exists():
            legacy_path.unlink()
        return True
    except OSError as exc:
        debug(f"删除会话目录失败: {session_id}: {exc}", "error")
        return False