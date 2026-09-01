"""
安全删除文件工具函数

特点：
1. 删除前会要求用户确认（可通过参数关闭，供自动化/测试场景使用）
2. 校验路径存在、是否为文件（默认不允许删除目录，除非显式开启）
3. 禁止删除一些危险/关键路径（如系统根目录、盘符根目录等）
4. 支持 dry_run（只演练不真删）
5. 优先尝试移入回收站（需要安装 send2trash），否则回退为永久删除，并会明确提示
"""

import os
import sys
from pathlib import Path

from Common.debug_log import debug
# 一些明显危险的路径前缀，禁止删除（可根据实际需要再扩充）
DANGEROUS_PATHS = {
    "/", "/root", "/home", "/etc", "/usr", "/bin", "/sbin",
    "/lib", "/var", "/boot", "/dev", "/proc", "/sys",
    "C:\\", "C:\\Windows", "C:\\Program Files",
}


class DeleteFileError(Exception):
    """删除文件时出现的可预期错误"""
    pass


def safe_delete_file(
    file_path: str,
    ask_confirmation: bool = True,
    allow_dir: bool = False,
    dry_run: bool = False,
    ) -> bool:
    """
    安全地删除一个文件。

    参数:
        file_path: 要删除的文件路径
        ask_confirmation: 是否在删除前询问用户确认（默认 True）
        allow_dir: 是否允许删除目录（默认 False，即只允许删除单个文件）
        dry_run: 是否只是演练，不实际删除（默认 False）

    返回:
        True 表示删除成功（或 dry_run 模式下校验通过）
        False 表示用户取消删除

    异常:
        DeleteFileError: 路径不存在、是危险路径、或类型不符合预期时抛出
    """
    # ask = input(f"你确定要删除 '{file_path}' 吗？此操作不可逆。[y/N]: ").strip().lower()
    # if ask != "y":
    #     debug("已取消删除。", "warning")
    #     return False
    path = Path(file_path).expanduser().resolve()
    debug(f"正在执行文件删除操作，文件: {path}")
    # 1. 存在性检查
    if not path.exists():
        raise DeleteFileError(f"路径不存在: {path}")

    # 2. 危险路径检查（避免误删系统关键目录）
    if str(path) in DANGEROUS_PATHS or path.parent == path:
        raise DeleteFileError(f"拒绝删除危险/系统关键路径: {path}")

    # 3. 类型检查
    if path.is_dir() and not allow_dir:
        raise DeleteFileError(
            f"目标是一个目录: {path}。如需删除目录请显式传入 allow_dir=True"
        )

    # 4. 二次确认
    if ask_confirmation:
        kind = "目录（及其所有内容）" if path.is_dir() else "文件"
        prompt = f"确认要删除{kind} '{path}' 吗？此操作不可逆。[y/N]: "
        answer = input(prompt).strip().lower()
        if answer not in ("y", "yes"):
            debug("已取消删除。", "warning")
            return False

    if dry_run:
        debug(f"[dry_run] 将会删除: {path}")
        return True

    # 5. 执行删除：优先移入回收站，失败则永久删除
    try:
        from send2trash import send2trash  # pip install send2trash
        send2trash(str(path))
        debug(f"已移入回收站: {path}")
    except ImportError:
        import shutil
        if path.is_dir():
            shutil.rmtree(path)
        else:
            os.remove(path)
        debug(f"已永久删除（未检测到 send2trash，无法移入回收站）: {path}", "warning")

    return True