"""会话级文件变更检查点：捕获写操作前快照，支持按步 / 按轮次回退。"""

from __future__ import annotations

from contextvars import ContextVar
from datetime import datetime
import json
import os
from pathlib import Path
import shutil
import uuid
from typing import Any

from Common.debug_log import debug
from Common.paths import get_user_cwd
from SessionManage.SessionStorage import session_root

FILE_CHECKPOINTS_DIR = "file_checkpoints"
INDEX_FILE_NAME = "index.json"
BLOBS_DIR_NAME = "blobs"
MAX_BLOB_BYTES = 20 * 1024 * 1024

# LoopTask 执行工具期间注入，供 MainToolCall 捕获快照。
_checkpoint_context: ContextVar[dict[str, Any] | None] = ContextVar(
    "file_checkpoint_context",
    default=None,
)

MUTATE_TOOLS = {
    "create_file",
    "edit_file",
    "multi_edit_file",
    "rename_file",
    "delete_file",
}

OPAQUE_TOOLS = {
    "run_bash_command",
    "convert_document",
    "apply_patch",
    "python_exec",
    "spreadsheet",
    "process_manage",
    "browser_action",
}


def set_checkpoint_context(
    session_id: str | None,
    run_id: str | None,
    tool_call_id: str | None = None,
) -> None:
    if not session_id or not run_id:
        _checkpoint_context.set(None)
        return
    _checkpoint_context.set(
        {
            "session_id": str(session_id),
            "run_id": str(run_id),
            "tool_call_id": str(tool_call_id or ""),
        }
    )


def clear_checkpoint_context() -> None:
    _checkpoint_context.set(None)


def get_checkpoint_context() -> dict[str, Any] | None:
    return _checkpoint_context.get()


def _checkpoints_root(session_id: str) -> Path:
    root = session_root(session_id) / FILE_CHECKPOINTS_DIR
    root.mkdir(parents=True, exist_ok=True)
    (root / BLOBS_DIR_NAME).mkdir(parents=True, exist_ok=True)
    return root


def _index_path(session_id: str) -> Path:
    return _checkpoints_root(session_id) / INDEX_FILE_NAME


def load_checkpoint_index(session_id: str) -> list[dict]:
    path = _index_path(session_id)
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    if not isinstance(data, list):
        return []
    return [item for item in data if isinstance(item, dict)]


def _save_checkpoint_index(session_id: str, entries: list[dict]) -> None:
    path = _index_path(session_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(
        json.dumps(entries, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    tmp.replace(path)


def _resolve_path(path: str | Path) -> Path | None:
    try:
        candidate = Path(str(path).strip().strip("\"'")).expanduser()
        if not candidate.is_absolute():
            candidate = (get_user_cwd() / candidate).resolve()
        else:
            candidate = candidate.resolve()
        return candidate
    except (OSError, RuntimeError, ValueError):
        return None


def _predict_rename_target(path: Path, new_name: str) -> Path | None:
    if not isinstance(new_name, str) or not new_name.strip():
        return None
    normalized = new_name.strip().strip("\"'").replace("\\", "/")
    file_name = normalized.split("/")[-1]
    if file_name in {"", ".", ".."}:
        return None
    _, old_ext = os.path.splitext(path.name)
    _, new_ext = os.path.splitext(file_name)
    final_name = file_name if new_ext else file_name + old_ext
    return (path.parent / final_name).resolve()


def _store_blob(session_id: str, source: Path) -> tuple[str | None, str | None]:
    """返回 (blob_id, error)。文件过大或不存在时 blob_id 为 None。"""
    if not source.is_file():
        return None, None
    try:
        size = source.stat().st_size
    except OSError as exc:
        return None, str(exc)
    if size > MAX_BLOB_BYTES:
        return None, f"文件过大（>{MAX_BLOB_BYTES} 字节），未保存快照"
    blob_id = uuid.uuid4().hex
    dest = _checkpoints_root(session_id) / BLOBS_DIR_NAME / blob_id
    try:
        shutil.copy2(source, dest)
    except OSError as exc:
        return None, str(exc)
    return blob_id, None


def _append_entry(session_id: str, entry: dict) -> dict:
    entries = load_checkpoint_index(session_id)
    entries.append(entry)
    _save_checkpoint_index(session_id, entries)
    return entry


def capture_before_mutation(tool_name: str, arguments: dict | None) -> dict | None:
    """在结构化写文件工具执行前捕获快照。无上下文时跳过。"""
    ctx = get_checkpoint_context()
    if not ctx or tool_name not in MUTATE_TOOLS:
        return None
    session_id = ctx["session_id"]
    args = arguments if isinstance(arguments, dict) else {}
    entry_id = uuid.uuid4().hex
    base = {
        "id": entry_id,
        "run_id": ctx["run_id"],
        "tool_call_id": ctx.get("tool_call_id") or "",
        "tool_name": tool_name,
        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "undone": False,
        "undoable": True,
        "note": "",
    }

    if tool_name in {"edit_file", "multi_edit_file"}:
        path = _resolve_path(args.get("path") or "")
        if path is None:
            return None
        blob_id, err = _store_blob(session_id, path)
        if not path.is_file():
            base.update(
                {
                    "op": "edit",
                    "path": str(path),
                    "undoable": False,
                    "note": f"目标文件不存在，跳过快照: {err or ''}".strip(),
                }
            )
        elif err:
            base.update(
                {
                    "op": "edit",
                    "path": str(path),
                    "existed": True,
                    "blob_id": None,
                    "undoable": False,
                    "note": err,
                }
            )
        else:
            base.update(
                {
                    "op": "edit",
                    "path": str(path),
                    "existed": True,
                    "blob_id": blob_id,
                }
            )
        return _append_entry(session_id, base)

    if tool_name == "create_file":
        path = _resolve_path(args.get("path") or "")
        if path is None:
            return None
        if path.is_file():
            blob_id, err = _store_blob(session_id, path)
            base.update(
                {
                    "op": "overwrite",
                    "path": str(path),
                    "existed": True,
                    "blob_id": blob_id,
                    "undoable": blob_id is not None,
                    "note": err or "",
                }
            )
        else:
            base.update(
                {
                    "op": "create",
                    "path": str(path),
                    "existed": False,
                    "blob_id": None,
                }
            )
        return _append_entry(session_id, base)

    if tool_name == "delete_file":
        path = _resolve_path(args.get("path") or args.get("file_path") or "")
        if path is None:
            return None
        blob_id, err = _store_blob(session_id, path)
        base.update(
            {
                "op": "delete",
                "path": str(path),
                "existed": path.is_file(),
                "blob_id": blob_id,
                "undoable": blob_id is not None,
                "note": err or ("" if path.is_file() else "删除前文件不存在"),
            }
        )
        if not path.is_file():
            base["undoable"] = False
        return _append_entry(session_id, base)

    if tool_name == "rename_file":
        path = _resolve_path(args.get("path") or "")
        if path is None:
            return None
        new_path = _predict_rename_target(path, str(args.get("new_name") or ""))
        base.update(
            {
                "op": "rename",
                "path": str(path),
                "new_path": str(new_path) if new_path else "",
                "existed": path.exists(),
                "blob_id": None,
                "undoable": bool(new_path) and path.exists(),
                "note": "" if new_path else "无法推断重命名目标",
            }
        )
        return _append_entry(session_id, base)

    return None


def record_opaque_mutation(tool_name: str, summary: str = "") -> dict | None:
    """记录不可自动回退的变更（bash / convert 等）。"""
    ctx = get_checkpoint_context()
    if not ctx:
        return None
    entry = {
        "id": uuid.uuid4().hex,
        "run_id": ctx["run_id"],
        "tool_call_id": ctx.get("tool_call_id") or "",
        "tool_name": tool_name,
        "op": "opaque",
        "path": "",
        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "undone": False,
        "undoable": False,
        "note": summary
        or "该工具可能改动了文件，但无法自动回退；请用 git 或手动处理",
    }
    return _append_entry(ctx["session_id"], entry)


def _restore_blob(session_id: str, blob_id: str, dest: Path) -> str | None:
    source = _checkpoints_root(session_id) / BLOBS_DIR_NAME / blob_id
    if not source.is_file():
        return f"快照缺失: {blob_id}"
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, dest)
    except OSError as exc:
        return str(exc)
    return None


def _undo_one_entry(session_id: str, entry: dict) -> tuple[bool, str]:
    if entry.get("undone"):
        return False, "该步骤已经回退过"
    if not entry.get("undoable", False):
        return False, entry.get("note") or "该步骤不可自动回退"

    op = entry.get("op")
    path = Path(str(entry.get("path") or ""))
    try:
        if op == "create":
            if path.is_file():
                path.unlink()
            return True, f"已删除新建文件: {path}"
        if op in {"edit", "overwrite"}:
            blob_id = entry.get("blob_id")
            if not blob_id:
                return False, "缺少内容快照，无法还原"
            err = _restore_blob(session_id, str(blob_id), path)
            if err:
                return False, err
            return True, f"已还原文件: {path}"
        if op == "delete":
            blob_id = entry.get("blob_id")
            if not blob_id:
                return False, "缺少删除前快照，无法恢复"
            err = _restore_blob(session_id, str(blob_id), path)
            if err:
                return False, err
            return True, f"已恢复删除文件: {path}"
        if op == "rename":
            new_path = Path(str(entry.get("new_path") or ""))
            if not new_path.exists():
                return False, f"重命名后的文件不存在: {new_path}"
            if path.exists():
                return False, f"原路径已存在，拒绝覆盖: {path}"
            path.parent.mkdir(parents=True, exist_ok=True)
            os.rename(new_path, path)
            return True, f"已撤销重命名: {new_path} → {path}"
    except OSError as exc:
        return False, str(exc)

    return False, f"未知操作类型: {op}"


def list_pending_checkpoints(session_id: str, *, limit: int = 30) -> list[dict]:
    entries = load_checkpoint_index(session_id)
    pending = [e for e in entries if not e.get("undone")]
    return pending[-limit:]


def undo_last_step(session_id: str) -> tuple[str, bool]:
    """回退最近一条尚未撤销的可回退记录。"""
    entries = load_checkpoint_index(session_id)
    # 找最近一条未 undone 的记录
    last_index = None
    for index in range(len(entries) - 1, -1, -1):
        if not entries[index].get("undone"):
            last_index = index
            break
    if last_index is None:
        return "没有可回退的文件改动", False

    entry = entries[last_index]
    if not entry.get("undoable", False):
        note = entry.get("note") or "最近一步不可自动回退"
        return (
            f"无法回退最近一步（{entry.get('tool_name')}: {note}）。"
            "可用 /undo list 查看，或 /undo run 回退上一整轮可还原改动。",
            False,
        )

    ok, message = _undo_one_entry(session_id, entry)
    if ok:
        entries[last_index] = {**entry, "undone": True}
        _save_checkpoint_index(session_id, entries)
        debug(f"undo step ok: {message}")
        return message, True
    return message, False


def undo_last_run(session_id: str) -> tuple[str, bool]:
    """回退上一轮 Agent 任务（同一 run_id）内所有尚未撤销的可回退改动。"""
    entries = load_checkpoint_index(session_id)
    target_run = None
    for entry in reversed(entries):
        if entry.get("undone"):
            continue
        target_run = entry.get("run_id")
        break
    if not target_run:
        return "没有可回退的任务轮次", False

    run_entries = [
        (i, e)
        for i, e in enumerate(entries)
        if e.get("run_id") == target_run and not e.get("undone")
    ]
    if not run_entries:
        return "该轮次没有剩余可回退改动", False

    restored: list[str] = []
    skipped: list[str] = []
    for index, entry in reversed(run_entries):
        if not entry.get("undoable", False):
            skipped.append(
                f"{entry.get('tool_name')}({entry.get('op')}): "
                f"{entry.get('note') or '不可自动回退'}"
            )
            entries[index] = {**entry, "undone": True}
            continue
        ok, message = _undo_one_entry(session_id, entry)
        if ok:
            entries[index] = {**entry, "undone": True}
            restored.append(message)
        else:
            skipped.append(message)

    _save_checkpoint_index(session_id, entries)

    lines = [f"已回退任务轮次 {str(target_run)[:8]}…"]
    if restored:
        lines.append(f"成功 {len(restored)} 项：")
        lines.extend(f"  - {item}" for item in restored)
    if skipped:
        lines.append(f"跳过/失败 {len(skipped)} 项：")
        lines.extend(f"  - {item}" for item in skipped)
    if not restored and skipped:
        return "\n".join(lines), False
    return "\n".join(lines), True


def format_checkpoint_list(session_id: str, *, limit: int = 20) -> str:
    pending = list_pending_checkpoints(session_id, limit=limit)
    if not pending:
        return "当前没有未回退的文件改动记录"
    lines = ["未回退的文件改动（旧 → 新）："]
    current_run = None
    for entry in pending:
        run_id = str(entry.get("run_id") or "")
        if run_id != current_run:
            current_run = run_id
            lines.append(f"\n[run {run_id[:8]}…]")
        flag = "可回退" if entry.get("undoable") else "不可回退"
        path = entry.get("path") or entry.get("new_path") or "-"
        lines.append(
            f"  · {entry.get('created_at')}  {entry.get('tool_name')} "
            f"{entry.get('op')}  {flag}  {path}"
        )
        if entry.get("note"):
            lines.append(f"      note: {entry['note']}")
    lines.append(
        "\n用法: /undo 或 /undo run 回退上一整轮；"
        "/undo step 回退最近一步；/undo list 查看列表"
    )
    return "\n".join(lines)