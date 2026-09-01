"""
列目录工具函数

特点：
1. 支持两种输出模式：
   - flat（扁平模式）：仅列出指定目录这一层的文件和子目录，不递归
   - tree（树形模式）：递归展示子目录结构，带缩进层级
2. 返回结构化结果（同时包含文本树和条目列表），便于 LLM 直接阅读，也便于程序解析
3. 对条目数和递归深度做上限保护，避免在大目录（如 node_modules）下爆 token
4. 拒绝读取不存在的路径；路径是文件时给出明确提示而非报错
"""

from pathlib import Path
from typing import List, Dict, Optional

from Common.debug_log import debug
# 单次列目录返回的最大条目数，防止超大目录刷屏 / 撑爆上下文
ListDirMaxEntries = 2000
# tree 模式默认最大递归深度，防止无限下钻
ListDirDefaultMaxDepth = 3


def list_dir(
    path: str = ".",
    mode: str = "flat",
    max_depth: int = ListDirDefaultMaxDepth,
    max_entries: int = ListDirMaxEntries,
    show_hidden: bool = True,
) -> Dict:
    """
    列出指定目录下的内容。

    参数:
        path: 目标目录路径，默认当前目录 "."
        mode: 输出模式，"flat"=仅本层；"tree"=递归树形
        max_depth: tree 模式下的最大递归深度（根目录为第 1 层）
        max_entries: 单次返回的最大条目数，超出后停止遍历并标记 truncated
        show_hidden: 是否包含隐藏文件/目录（以 . 开头的条目），默认 True

    返回:
        字典，结构如下：
        {
            "path": "<解析后的绝对路径>",
            "mode": "flat" | "tree",
            "truncated": bool,                # 是否因超过 max_entries 而截断
            "text": "<人眼/LLM 可读的文本树>",
            "entries": [                      # 结构化条目列表
                {"name": "...", "type": "file"|"dir", "path": "...", "size": int},
                ...
            ]
        }
        出错时返回 {"error": "<错误描述>"}。
    """
    # ---- 参数校验 ----
    if not isinstance(path, str) or not path.strip():
        return {"error": "Error in list_dir: path 不能为空"}

    if mode not in {"flat", "tree"}:
        return {"error": f"Error in list_dir: mode 仅支持 flat 或 tree，收到 {mode!r}"}

    # max_depth / max_entries 必须是正整数
    try:
        max_depth = int(max_depth)
        max_entries = int(max_entries)
    except (TypeError, ValueError):
        return {"error": "Error in list_dir: max_depth 与 max_entries 必须是整数"}
    if max_depth < 1:
        return {"error": "Error in list_dir: max_depth 必须 >= 1"}
    if max_entries < 1:
        return {"error": "Error in list_dir: max_entries 必须 >= 1"}

    # ---- 路径解析 ----
    root = Path(path).expanduser().resolve()
    if not root.exists():
        msg = f"Error in list_dir: 路径不存在: {root}"
        debug(msg, "error")
        return {"error": msg}
    # 若指向文件，给出明确提示而非直接报错，方便模型修正
    if root.is_file():
        msg = f"Error in list_dir: {root} 是文件而非目录，请改用 read_file 读取"
        debug(msg, "error")
        return {"error": msg}

    debug(f"正在执行 list_dir 操作，目录: {root}, mode: {mode}")

    # ---- 遍历收集 ----
    entries: List[Dict] = []          # 结构化条目列表
    text_lines: List[str] = []        # 文本树的行
    # 用可变对象包装计数器，便于在闭包/嵌套函数中修改
    counter = {"count": 0, "truncated": False}

    def _should_skip(name: str) -> bool:
        """是否跳过该条目（隐藏文件过滤）。"""
        return (not show_hidden) and name.startswith(".")

    def _make_entry(p: Path, name: Optional[str] = None) -> Dict:
        """构造单个条目的结构化字典。"""
        try:
            size = p.stat().st_size if p.is_file() else 0
        except OSError:
            size = -1  # 无法获取大小时用 -1 标记，不阻断流程
        return {
            "name": name if name is not None else p.name,
            "type": "dir" if p.is_dir() else "file",
            "path": str(p),
            "size": size,
        }

    def _walk_flat(dir_path: Path):
        """flat 模式：只遍历当前这一层。"""
        # 排序：目录在前、文件在后；同类按名称排序，保证输出稳定可复现
        try:
            children = sorted(dir_path.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))
        except (PermissionError, OSError) as e:
            text_lines.append(f"[无权限访问] {dir_path}: {e}")
            return
        for child in children:
            if _should_skip(child.name):
                continue
            if counter["count"] >= max_entries:
                counter["truncated"] = True
                return
            entries.append(_make_entry(child))
            text_lines.append(f"{child.name}{'/' if child.is_dir() else ''}")
            counter["count"] += 1

    def _walk_tree(dir_path: Path, prefix: str, depth: int):
        """tree 模式：递归遍历，带缩进前缀。"""
        if depth > max_depth:
            return
        try:
            children = sorted(dir_path.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))
        except (PermissionError, OSError) as e:
            text_lines.append(f"{prefix}[无权限访问] {e}")
            return

        last_idx = len(children) - 1
        for idx, child in enumerate(children):
            if _should_skip(child.name):
                continue
            if counter["count"] >= max_entries:
                counter["truncated"] = True
                return

            is_last = (idx == last_idx)
            # 树形连接符：最后一项用 └──，其余用 ├──
            connector = "└── " if is_last else "├── "
            suffix = "/" if child.is_dir() else ""
            text_lines.append(f"{prefix}{connector}{child.name}{suffix}")
            entries.append(_make_entry(child))
            counter["count"] += 1

            # 子目录继续递归；缩进前缀按是否为最后一项分支
            if child.is_dir():
                next_prefix = prefix + ("    " if is_last else "│   ")
                _walk_tree(child, next_prefix, depth + 1)

    # ---- 执行遍历 ----
    if mode == "flat":
        _walk_flat(root)
    else:
        # tree 模式先把根节点本身输出
        text_lines.append(f"{root}/")
        _walk_tree(root, "", 1)

    return {
        "path": str(root),
        "mode": mode,
        "truncated": counter["truncated"],
        "text": "\n".join(text_lines),
        "entries": entries,
    }