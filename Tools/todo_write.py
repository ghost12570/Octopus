"""
任务清单工具

让模型自己规划并跟踪当前会话的子任务列表，对复杂任务尤其重要：
1. 模型在动手前先拆解出 todo list，后续每一步按清单推进，避免"东一榔头西一棒子"
2. 每完成一步就把对应项标记为 completed，使进度对模型和用户都可见
3. 全部完成后清单即为执行记录，便于回溯

实现说明：
- 会话级状态（TodoStore）用模块级全局变量保存，生命周期跟随整个 Python 进程
- 工具本身不直接打印，而是返回 JSON 字符串，由主循环回填给 LLM
"""

import json

from Common.debug_log import debug
# 单个会话最多允许的 todo 条目数，防止模型无限堆任务
TodoMaxEntries = 50


class _TodoStore:
    """
    任务清单的内存存储。
    一个进程内只维护一份清单（单会话场景足够）；如需多会话隔离，可改为按 session_id 分桶。
    """

    def __init__(self):
        self._items: list[dict] = []  # 当前任务列表

    def get(self) -> list[dict]:
        """返回当前任务列表的浅拷贝，避免外部直接修改内部状态。"""
        return list(self._items)

    def set(self, items: list[dict]) -> None:
        """整体覆盖任务列表。"""
        self._items = list(items)


# 全局唯一的任务清单实例
TodoStore = _TodoStore()


def _render_todos(items: list[dict]) -> str:
    """
    把任务列表渲染成人眼/LLM 可读的多行文本。
    形如：
      [1] in_progress  规划工具实现
      [2] pending      注册到 Tools.json
      [3] completed    写 todo_write.py
    """
    if not items:
        return "(空) 当前没有任务"
    lines = []
    for idx, item in enumerate(items, start=1):
        status = item.get("status", "pending")
        content = item.get("content", "")
        active_form = item.get("activeForm", "")
        # 若有 activeForm（进行时描述），追加在后面便于阅读
        suffix = f"  [{active_form}]" if active_form else ""
        lines.append(f"[{idx}] {status}{suffix}  {content}")
    return "\n".join(lines)


def todo_write(todos: list[dict]) -> str:
    """
    整体更新当前会话的任务清单（覆盖式写入）。

    参数:
        todos: 任务列表，每个元素是 dict，字段：
            - content    (str): 任务内容描述，必填
            - status     (str): "pending" | "in_progress" | "completed"，默认 pending
            - activeForm (str): 可选，进行时态的简短描述（如 "正在写实现"）

    返回:
        JSON 字符串，形如 {"ok": true, "text": "<渲染后的清单>"}。
        校验失败时返回 {"ok": false, "error": "..."}。
    """
    # ---- 基本校验 ----
    if not isinstance(todos, list):
        return json.dumps({"ok": False, "error": "todos 必须是列表"}, ensure_ascii=False)
    if len(todos) > TodoMaxEntries:
        return json.dumps(
            {"ok": False, "error": f"任务条目数 {len(todos)} 超过上限 {TodoMaxEntries}"},
            ensure_ascii=False,
        )

    ValidStatuses = {"pending", "in_progress", "completed"}
    cleaned: list[dict] = []
    for idx, item in enumerate(todos):
        if not isinstance(item, dict):
            return json.dumps(
                {"ok": False, "error": f"todos[{idx}] 必须是字典"}, ensure_ascii=False
            )

        content = item.get("content")
        if not isinstance(content, str) or not content.strip():
            return json.dumps(
                {"ok": False, "error": f"todos[{idx}] 缺少 content 或 content 为空"},
                ensure_ascii=False,
            )

        # status 缺省为 pending，非法值统一兜底为 pending
        status = item.get("status", "pending")
        if status not in ValidStatuses:
            status = "pending"

        # activeForm 可选，缺省为空串
        active_form = item.get("activeForm", "")
        if not isinstance(active_form, str):
            active_form = ""

        cleaned.append(
            {
                "content": content.strip(),
                "status": status,
                "activeForm": active_form,
            }
        )

    # ---- 写入全局存储并返回渲染结果 ----
    TodoStore.set(cleaned)
    debug(f"正在执行 todo_write 函数，更新任务清单（共 {len(cleaned)} 项）")
    return json.dumps(
        {
            "ok": True,
            "count": len(cleaned),
            "todos": cleaned,
            "text": _render_todos(cleaned),
        },
        ensure_ascii=False,
    )