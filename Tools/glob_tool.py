import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import List, Dict, Optional

 
def glob_search(
    pattern: str,
    path: str = ".",
    recursive: bool = True,
    max_results: int = 500,
) -> List[str]:
    """
    按文件名通配符模式查找文件。
 
    参数:
        pattern: 通配符模式，例如 "*.py"、"**/*.log"
        path: 起始搜索目录
        recursive: 是否递归查找子目录（当 pattern 未包含 ** 时生效）
        max_results: 最多返回多少个文件路径
 
    返回:
        匹配到的文件路径列表（字符串）
    """
    p = Path(path)
    if not p.exists():
        return []
 
    glob_pattern = pattern if "**" in pattern or not recursive else f"**/{pattern}"
    matcher = p.rglob(pattern) if recursive else p.glob(pattern)
 
    results = []
    for match in matcher:
        if match.is_file():
            results.append(str(match))
        if len(results) >= max_results:
            break
 
    return results
 