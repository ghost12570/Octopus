"""
统一 Diff / Patch 应用工具

接收 unified diff 文本并应用到工作区文件，适合 Agent 一次改多个文件位点。
比多次 edit_file 更高效，也比整文件 create_file 覆盖更安全。
参考 GenericAgent file_patch / Aider apply_diff 的思路；纯 Python 实现，
优先尝试系统 patch 命令，失败则回退到简易 unified-diff 解析器。
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Optional

from Common.debug_log import debug

MAX_PATCH_CHARS = 500_000


def _error(message: str) -> str:
    debug(f"apply_patch: {message}", "error")
    return json.dumps({"ok": False, "error": message}, ensure_ascii=False)


def _parse_and_apply_python(patch_text: str, cwd: Path, dry_run: bool) -> dict:
    """
    简易 unified diff 应用器（仅支持修改已存在文件，不处理 /dev/null 新建删除的复杂场景）。
    """
    # 按文件拆分
    file_chunks = re.split(r"(?=^diff --git |\n(?=--- ))", patch_text, flags=re.M)
    # 也支持没有 diff --git 头、只有 --- / +++ 的格式
    if len(file_chunks) <= 1:
        file_chunks = re.split(r"(?=^--- )", patch_text, flags=re.M)

    applied = []
    for chunk in file_chunks:
        chunk = chunk.strip()
        if not chunk or not chunk.startswith("---"):
            # 尝试从 diff --git 块里找 ---
            m_old = re.search(r"^---\s+(.+)$", chunk, re.M)
            m_new = re.search(r"^\+\+\+\s+(.+)$", chunk, re.M)
            if not m_old or not m_new:
                continue
        else:
            m_old = re.search(r"^---\s+(.+)$", chunk, re.M)
            m_new = re.search(r"^\+\+\+\s+(.+)$", chunk, re.M)
            if not m_old or not m_new:
                continue

        old_path = m_old.group(1).strip()
        new_path = m_new.group(1).strip()
        # 去掉 a/ b/ 前缀与时间戳
        old_path = re.sub(r"\t.*$", "", old_path)
        new_path = re.sub(r"\t.*$", "", new_path)
        if old_path.startswith("a/"):
            old_path = old_path[2:]
        if new_path.startswith("b/"):
            new_path = new_path[2:]

        if old_path == "/dev/null":
            return {"ok": False, "error": "纯 Python 回退器暂不支持新建文件的 patch，请安装 GNU patch 或改用 create_file"}
        if new_path == "/dev/null":
            return {"ok": False, "error": "纯 Python 回退器暂不支持删除文件的 patch"}

        target = cwd / new_path
        if not target.exists():
            alt = cwd / old_path
            if alt.exists():
                target = alt
            else:
                return {"ok": False, "error": f"目标文件不存在: {target}"}

        try:
            original = target.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            return {"ok": False, "error": f"文件不是 UTF-8: {target}"}
        except OSError as e:
            return {"ok": False, "error": f"读取失败: {e}"}

        # 规范化：统一用无换行列表操作，最后用原文件换行风格写回
        nl = "\n"
        if original.endswith("\r\n") or "\r\n" in original[:200]:
            nl = "\r\n"
        src = original.splitlines()
        out: list[str] = []
        src_i = 0

        hunks = list(re.finditer(r"^@@\s+-(\d+)(?:,(\d+))?\s+\+(\d+)(?:,(\d+))?\s+@@", chunk, re.M))
        if not hunks:
            return {"ok": False, "error": f"未找到 hunk: {new_path}"}

        for hi, hm in enumerate(hunks):
            old_start = int(hm.group(1)) - 1  # 0-based
            # 复制 hunk 前未改动部分
            while src_i < old_start and src_i < len(src):
                out.append(src[src_i])
                src_i += 1

            # 取出本 hunk 内容行（跳过 @@ 后的前导空串，那是换行切分产物）
            start = hm.end()
            end = hunks[hi + 1].start() if hi + 1 < len(hunks) else len(chunk)
            hunk_body = chunk[start:end].splitlines()
            for raw in hunk_body:
                if raw.startswith("diff ") or raw.startswith("--- ") or raw.startswith("+++ "):
                    break
                if raw.startswith("\\"):  # \ No newline at end of file
                    continue
                if raw == "":
                    # splitlines 产生的空串，不是合法 diff 行，跳过
                    continue
                tag = raw[0]
                if tag not in " +-":
                    # 无合法前缀则结束本 hunk（可能进入下一个文件头）
                    break
                content = raw[1:]
                if tag == " ":
                    if src_i >= len(src) or src[src_i] != content:
                        return {
                            "ok": False,
                            "error": f"上下文不匹配 @ {target} 行 {src_i + 1}: 期望 {content!r}",
                        }
                    out.append(src[src_i])
                    src_i += 1
                elif tag == "-":
                    if src_i >= len(src) or src[src_i] != content:
                        return {
                            "ok": False,
                            "error": f"删除行不匹配 @ {target} 行 {src_i + 1}: 期望 {content!r}",
                        }
                    src_i += 1
                elif tag == "+":
                    out.append(content)

        while src_i < len(src):
            out.append(src[src_i])
            src_i += 1

        new_text = nl.join(out)
        if original.endswith(nl) and not new_text.endswith(nl):
            new_text += nl

        if not dry_run:
            target.write_text(new_text, encoding="utf-8")
        applied.append(str(target))

    if not applied:
        return {"ok": False, "error": "未能从 patch 中解析出任何文件变更"}
    return {"ok": True, "files": applied, "dry_run": dry_run, "engine": "python"}


def apply_patch(
    patch: str,
    cwd: str = ".",
    dry_run: bool = False,
) -> str:
    """
    将 unified diff 应用到 cwd 下的文件。

    优先调用系统 `patch -p1`，不可用时回退到纯 Python 解析器。
    """
    if not isinstance(patch, str) or not patch.strip():
        return _error("patch 不能为空")
    if len(patch) > MAX_PATCH_CHARS:
        return _error(f"patch 过长，上限 {MAX_PATCH_CHARS} 字符")
    if not isinstance(dry_run, bool):
        return _error("dry_run 必须是布尔值")

    root = Path(cwd.strip() if isinstance(cwd, str) else ".").expanduser()
    if not root.is_dir():
        return _error(f"工作目录不存在: {root}")

    # 尝试系统 patch
    try:
        cmd = ["patch", "-p1", "--forward", "--reject-file=-"]
        if dry_run:
            cmd.append("--dry-run")
        proc = subprocess.run(
            cmd,
            input=patch,
            cwd=str(root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
        if proc.returncode == 0:
            return json.dumps(
                {
                    "ok": True,
                    "engine": "patch",
                    "dry_run": dry_run,
                    "stdout": (proc.stdout or "").strip(),
                    "stderr": (proc.stderr or "").strip(),
                    "cwd": str(root.resolve()),
                },
                ensure_ascii=False,
            )
        # 非 0 不一定失败到不能用 python 回退；若 patch 不存在会 FileNotFoundError
        debug(f"apply_patch: 系统 patch 返回 {proc.returncode}，尝试 Python 回退")
    except FileNotFoundError:
        debug("apply_patch: 系统无 patch 命令，使用 Python 回退")
    except subprocess.TimeoutExpired:
        return _error("系统 patch 超时")
    except OSError as e:
        debug(f"apply_patch: 系统 patch 失败: {e}")

    result = _parse_and_apply_python(patch, root, dry_run)
    result["cwd"] = str(root.resolve())
    return json.dumps(result, ensure_ascii=False)