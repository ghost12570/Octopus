"""
跨会话持久记忆工具

参考 Mem0 / GenericAgent 长期记忆思路：把关键事实、用户偏好、项目约定
以 JSON 文件持久化，支持 add / get / search / list / delete / update。
与 todo_write（会话内任务清单）互补——memory 跨重启仍保留。
"""

from __future__ import annotations

import json
import re
import time
import uuid
from pathlib import Path
from typing import Optional

from Common.debug_log import debug

MEMORY_DIR = Path(__file__).resolve().parent.parent / "tmp" / "agent_memory"
DEFAULT_STORE = "default"
MAX_CONTENT_CHARS = 8000
MAX_ENTRIES = 500


def _error(message: str) -> str:
    debug(f"memory_store: {message}", "error")
    return json.dumps({"ok": False, "error": message}, ensure_ascii=False)


def _store_path(namespace: str) -> Path:
    safe = re.sub(r"[^\w\-.]", "_", namespace.strip()) or DEFAULT_STORE
    MEMORY_DIR.mkdir(parents=True, exist_ok=True)
    return MEMORY_DIR / f"{safe}.json"


def _load(namespace: str) -> list[dict]:
    path = _store_path(namespace)
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, json.JSONDecodeError):
        return []


def _save(namespace: str, items: list[dict]) -> None:
    path = _store_path(namespace)
    path.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")


def memory_store(
    action: str,
    content: str = "",
    memory_id: str = "",
    query: str = "",
    tags: Optional[list] = None,
    namespace: str = DEFAULT_STORE,
    limit: int = 20,
) -> str:
    """
    持久记忆 CRUD。

    action: add | get | search | list | delete | update
    """
    if not isinstance(action, str) or not action.strip():
        return _error("action 不能为空")
    action = action.strip().lower()
    if action not in {"add", "get", "search", "list", "delete", "update"}:
        return _error("action 必须是 add/get/search/list/delete/update")

    if not isinstance(namespace, str) or not namespace.strip():
        return _error("namespace 不能为空")
    namespace = namespace.strip()

    try:
        limit = int(limit)
    except (TypeError, ValueError):
        return _error("limit 必须是整数")
    limit = max(1, min(limit, 100))

    tags = tags or []
    if not isinstance(tags, list):
        return _error("tags 必须是字符串列表")
    clean_tags = []
    for t in tags:
        if isinstance(t, str) and t.strip():
            clean_tags.append(t.strip())

    items = _load(namespace)
    now = time.strftime("%Y-%m-%dT%H:%M:%S")

    if action == "add":
        if not isinstance(content, str) or not content.strip():
            return _error("add 需要 content")
        if len(content) > MAX_CONTENT_CHARS:
            return _error(f"content 超过上限 {MAX_CONTENT_CHARS}")
        if len(items) >= MAX_ENTRIES:
            return _error(f"记忆条数已达上限 {MAX_ENTRIES}，请先删除旧条目")
        entry = {
            "id": uuid.uuid4().hex[:12],
            "content": content.strip(),
            "tags": clean_tags,
            "created_at": now,
            "updated_at": now,
        }
        items.append(entry)
        _save(namespace, items)
        return json.dumps({"ok": True, "action": "add", "entry": entry, "total": len(items)}, ensure_ascii=False)

    if action == "get":
        if not memory_id:
            return _error("get 需要 memory_id")
        for e in items:
            if e.get("id") == memory_id:
                return json.dumps({"ok": True, "action": "get", "entry": e}, ensure_ascii=False)
        return _error(f"未找到记忆: {memory_id}")

    if action == "list":
        subset = items[-limit:]
        return json.dumps(
            {"ok": True, "action": "list", "entries": subset, "total": len(items), "namespace": namespace},
            ensure_ascii=False,
        )

    if action == "search":
        q = (query or content or "").strip().lower()
        if not q:
            return _error("search 需要 query（或 content）")
        hits = []
        for e in items:
            text = (e.get("content") or "").lower()
            tag_text = " ".join(e.get("tags") or []).lower()
            if q in text or q in tag_text or any(q in t for t in tag_text.split()):
                hits.append(e)
            elif clean_tags and any(t in (e.get("tags") or []) for t in clean_tags):
                hits.append(e)
        return json.dumps(
            {"ok": True, "action": "search", "query": q, "entries": hits[:limit], "total_hits": len(hits)},
            ensure_ascii=False,
        )

    if action == "delete":
        if not memory_id:
            return _error("delete 需要 memory_id")
        new_items = [e for e in items if e.get("id") != memory_id]
        if len(new_items) == len(items):
            return _error(f"未找到记忆: {memory_id}")
        _save(namespace, new_items)
        return json.dumps({"ok": True, "action": "delete", "memory_id": memory_id, "total": len(new_items)}, ensure_ascii=False)

    if action == "update":
        if not memory_id:
            return _error("update 需要 memory_id")
        if not isinstance(content, str) or not content.strip():
            return _error("update 需要 content")
        for e in items:
            if e.get("id") == memory_id:
                e["content"] = content.strip()
                if clean_tags:
                    e["tags"] = clean_tags
                e["updated_at"] = now
                _save(namespace, items)
                return json.dumps({"ok": True, "action": "update", "entry": e}, ensure_ascii=False)
        return _error(f"未找到记忆: {memory_id}")

    return _error(f"未知 action: {action}")