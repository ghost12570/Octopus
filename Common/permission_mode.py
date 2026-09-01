"""权限模式（manual / auto / super）读写公共模块。

UI 进程与 Agent 进程分属不同 Python 解释器，权限模式需跨进程共享。
复用 config/config.json 作为载体（与 model_select 同机制），由本模块
统一负责读取与原子写回。Agent 在每次执行工具前现读模式，因此 UI 侧
切换模式后下一次工具调用即时生效。
"""

from __future__ import annotations

import json
from pathlib import Path

from Common.debug_log import debug

# 配置文件路径：相对工作目录的 config/config.json。
_CONFIG_PATH = Path("config") / "config.json"

# 三种权限模式：
# - manual：所有工具调用都弹确认框（含只读类）。
# - auto：破坏性工具弹确认，只读类直接放行。
# - super：全部自动执行，不问用户。
# - ask：仅问答模式，禁用所有工具和技能。
PERMISSION_MODES = ["manual", "auto", "super", "ask"]

# 缺省模式：config.json 未写入 permission_mode 时回退使用。
DEFAULT_PERMISSION_MODE = "auto"

# 模式显示标签（中英文混合，用于 UI 状态栏与选择器）。
MODE_LABELS = {
    "manual": "Manual",
    "auto": "Auto",
    "super": "Super",
    "ask": "Ask",
}

# 模式简短说明（用于 /mode 选择器的选项描述）。
MODE_DESCRIPTIONS = {
    "manual": "所有操作都弹确认框",
    "auto": "破坏性操作弹确认，只读类放行",
    "super": "全部自动执行，不问用户",
    "ask": "仅问答模式，禁用所有工具和技能",
}


def load_permission_mode() -> str:
    """读取当前权限模式。

    config.json 不存在、不是合法 JSON、或 permission_mode 字段缺失/非法时，
    一律回退 DEFAULT_PERMISSION_MODE，绝不抛异常（调用方按字符串处理即可）。
    """
    try:
        config = json.loads(_CONFIG_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, TypeError):
        return DEFAULT_PERMISSION_MODE
    if not isinstance(config, dict):
        return DEFAULT_PERMISSION_MODE
    mode = str(config.get("permission_mode") or "").strip().lower()
    if mode not in PERMISSION_MODES:
        return DEFAULT_PERMISSION_MODE
    return mode


def save_permission_mode(mode: str) -> bool:
    """原子写回权限模式。成功返回 True，失败返回 False。

    采用 .json.tmp -> replace 的原子替换（与 UI 切换模型同写法），
    避免并发读到半截 JSON。mode 非法时直接拒绝写入。
    """
    if mode not in PERMISSION_MODES:
        debug(f"非法权限模式，拒绝写入: {mode}", "warning")
        return False
    try:
        # 文件不存在时按空字典起步，保留其它字段（如 model_select）。
        try:
            config = json.loads(_CONFIG_PATH.read_text(encoding="utf-8"))
            if not isinstance(config, dict):
                config = {}
        except (OSError, json.JSONDecodeError, TypeError):
            config = {}
        config["permission_mode"] = mode
        temporary_path = _CONFIG_PATH.with_suffix(".json.tmp")
        temporary_path.write_text(
            json.dumps(config, ensure_ascii=False, indent=4) + "\n",
            encoding="utf-8",
        )
        temporary_path.replace(_CONFIG_PATH)
        return True
    except OSError as exc:
        debug(f"保存权限模式失败: {exc}", "error")
        return False