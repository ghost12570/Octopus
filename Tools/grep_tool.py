import glob
import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import List, Dict, Optional


from Common.debug_log import debug
# 项目级 ripgrep 所在目录（bin/ 与本工具的 Tools/ 同级，位于项目根下）
# 设计意图：把 rg 二进制随项目一起分发，让工程在任何机器上都能开箱即用，
# 不依赖目标机器是否安装了 ripgrep。
_PROJECT_BIN_DIR = Path(__file__).resolve().parent.parent / "bin"


def _find_rg() -> Optional[str]:
    """
    定位可用的 rg 可执行文件路径，按优先级依次尝试：
      1. 项目自带的 bin/rg(.exe)        —— 项目级分发，最可靠
      2. 系统 PATH 中的 rg              —— 用户自己装了 ripgrep 时复用
      3. 都找不到则返回 None            —— 调用方应回退到纯 Python 实现

    返回:
        rg 可执行文件的绝对路径字符串，或 None
    """
    # ---- 1. 项目级 bin/ 目录 ----
    # Windows 下是 rg.exe，类 Unix 下是 rg；用 glob 兼容两种命名
    if _PROJECT_BIN_DIR.is_dir():
        # 倒序排列，确保多个版本时优先取最新（版本号大的字典序靠后）
        candidates = sorted(
            glob.glob(str(_PROJECT_BIN_DIR / "rg*")),
            reverse=True,
        )
        for cand in candidates:
            # 跳过 LICENSE / README 等非可执行文件，只认 rg 或 rg.exe
            name = os.path.basename(cand).lower()
            if name in ("rg", "rg.exe"):
                return cand

    # ---- 2. 系统 PATH ----
    path_rg = shutil.which("rg")
    if path_rg:
        return path_rg

    # ---- 3. 都没有 ----
    return None


def _grep_with_ripgrep(
    rg_path: str,
    pattern: str,
    path: str,
    ignore_case: bool = False,
    max_results: int = 200,
) -> List[Dict]:
    """
    调用指定的 rg 可执行文件执行搜索，返回结构化结果。

    参数:
        rg_path:  rg 可执行文件路径（由 _find_rg() 定位）
        pattern:  正则表达式
        path:     搜索的文件或目录路径
        ignore_case: 是否忽略大小写
        max_results: 最多返回多少条匹配结果

    返回:
        列表，每项包含 file / line / content
    """
    # 用 --json 输出结构化结果，便于解析；--no-heading 保持每条匹配独立一行
    cmd = [rg_path, "--json", "--no-heading", pattern, path]
    if ignore_case:
        cmd.insert(1, "-i")  # 插到 rg_path 之后，开启忽略大小写

    # 启动子进程；encoding/errors 设置避免 Windows 下中文乱码导致崩溃
    proc = subprocess.run(
        cmd, capture_output=True, text=True, encoding="utf-8", errors="ignore"
    )

    results = []
    # rg --json 每行一个 JSON 对象，逐行解析
    for line in proc.stdout.splitlines():
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue  # 跳过无法解析的行（如非 JSON 的告警输出）
        if obj.get("type") != "match":
            continue  # 只关心 match 类型，忽略 summary / context 等
        data = obj["data"]
        results.append({
            "file": data["path"]["text"],
            "line": data["line_number"],
            "content": data["lines"]["text"].rstrip("\n"),
        })
        if len(results) >= max_results:
            break  # 达到上限立即停止解析

    return results


def _grep_with_python(
    pattern: str,
    path: str,
    ignore_case: bool = False,
    max_results: int = 200,
) -> List[Dict]:
    """纯 Python 回退实现，无外部依赖，用于没有 rg 可用的场景"""
    flags = re.IGNORECASE if ignore_case else 0
    regex = re.compile(pattern, flags)
    results = []

    p = Path(path)
    # 目录则递归搜索所有文件，单文件则直接处理
    files = p.rglob("*") if p.is_dir() else [p]

    for file in files:
        if not file.is_file():
            continue
        try:
            with open(file, "r", encoding="utf-8", errors="ignore") as f:
                for lineno, line in enumerate(f, 1):
                    if regex.search(line):
                        results.append({
                            "file": str(file),
                            "line": lineno,
                            "content": line.rstrip("\n"),
                        })
                        if len(results) >= max_results:
                            return results  # 达到上限直接返回
        except (PermissionError, OSError):
            continue  # 跳过无权限或无法访问的文件

    return results


def grep_search(
    pattern: str,
    path: str = ".",
    ignore_case: bool = False,
    max_results: int = 200,
) -> List[Dict]:
    """
    在指定路径下搜索匹配正则表达式的行。

    优先使用 ripgrep（先项目自带 bin/rg，再系统 PATH 中的 rg）以获得更好性能；
    两者都不可用时自动回退到纯 Python 实现，保证功能可用。

    参数:
        pattern: 正则表达式
        path: 搜索的文件或目录路径，默认当前目录
        ignore_case: 是否忽略大小写
        max_results: 最多返回多少条匹配结果

    返回:
        列表，每项包含 file / line / content
    """
    rg_path = _find_rg()
    if rg_path:
        # 标注本次用的是哪个 rg，便于调试；项目级会带路径，系统级只显示 rg
        rg_label = "项目级" if str(_PROJECT_BIN_DIR) in os.path.normpath(rg_path) else "系统级"
        debug(f"[grep] 使用 {rg_label} ripgrep: {rg_path}")
        return _grep_with_ripgrep(rg_path, pattern, path, ignore_case, max_results)
    # 既没有项目级 rg，也没有系统级 rg，回退纯 Python
    debug("[grep] 未找到 ripgrep，回退到纯 Python 实现", "warning")
    return _grep_with_python(pattern, path, ignore_case, max_results)