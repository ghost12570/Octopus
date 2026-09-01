"""
Skill 包文件生成器 -- 把 LLM 返回的 JSON 解析后写入磁盘，并注册到路由表。

职责：
  1. 解析 LLM 返回的 JSON，校验必填字段
  2. 创建 Skill 文件夹（Skill/{skill_name}/）
  3. 写入 SKILL.md、脚本文件、子文档
  4. （可选）自动追加注册到 skill_router.yaml
  5. 生成完成后返回结构化报告
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Optional

# 项目根目录：SkillGenerator/generator.py 往上三层
_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
_SKILL_DIR = _PROJECT_ROOT / "Skill"
_ROUTER_YAML = _SKILL_DIR / "Router" / "skill_router.yaml"


def _validate_skill_name(name: str) -> bool:
    """校验 Skill 名称是否为合法 PascalCase。"""
    if not name:
        return False
    # PascalCase：首字母大写，只含字母数字，不含空格/下划线/连字符
    return bool(re.match(r"^[A-Z][a-zA-Z0-9]+$", name))


def _sanitize_filename(filename: str) -> str:
    """清理文件名，防止路径穿越。只保留文件名部分。"""
    # 只取文件名，去掉任何路径前缀
    safe = os.path.basename(filename)
    # 去掉危险的字符
    safe = re.sub(r'[<>:"/\\|?*]', "", safe)
    return safe or "untitled"


def parse_llm_response(raw_json: dict) -> dict:
    """校验并规范化 LLM 返回的 JSON 结构。

    Returns:
        规范化后的 dict，包含:
        - skill_name (str)
        - trigger_keywords (list[str])
        - skill_md (str)
        - script_filename (str | None)
        - script_content (str | None)
        - sub_docs (list[dict])

    Raises:
        ValueError: 必填字段缺失或非法时抛出
    """
    if not isinstance(raw_json, dict):
        raise ValueError("LLM 返回的不是 JSON 对象")

    skill_name = raw_json.get("skill_name", "").strip()
    if not skill_name:
        raise ValueError("skill_name 为空")
    if not _validate_skill_name(skill_name):
        raise ValueError(f"skill_name '{skill_name}' 不是合法的 PascalCase 名称（如 MySkill、CanDecoder）")

    skill_md = raw_json.get("skill_md", "").strip()
    if not skill_md:
        raise ValueError("skill_md 内容为空")

    trigger_keywords = raw_json.get("trigger_keywords", [])
    if not isinstance(trigger_keywords, list) or len(trigger_keywords) == 0:
        raise ValueError("trigger_keywords 为空或非列表")

    script_filename = raw_json.get("script_filename")
    script_content = raw_json.get("script_content")
    # 两者要么都有，要么都无
    if bool(script_filename) != bool(script_content):
        raise ValueError("script_filename 和 script_content 必须同时有值或同时为 null")

    sub_docs = raw_json.get("sub_docs", [])
    if not isinstance(sub_docs, list):
        sub_docs = []

    return {
        "skill_name": skill_name,
        "trigger_keywords": [str(k) for k in trigger_keywords],
        "skill_md": skill_md,
        "script_filename": script_filename,
        "script_content": script_content,
        "sub_docs": sub_docs,
    }


def generate_skill_package(
    parsed: dict,
    output_dir: Optional[str] = None,
    auto_register: bool = True,
) -> dict:
    """把解析后的 Skill 数据写入磁盘。

    Args:
        parsed: parse_llm_response 的返回值
        output_dir: 输出根目录，默认为项目 Skill/ 目录
        auto_register: 是否自动追加注册到 skill_router.yaml

    Returns:
        生成报告 dict:
        {
            "ok": bool,
            "skill_dir": str,          # 生成的文件夹路径
            "files": [str, ...],       # 生成的文件列表（相对路径）
            "registered": bool,        # 是否注册成功
            "message": str,            # 摘要信息
        }
    """
    skill_name = parsed["skill_name"]

    # 确定输出根目录
    base_dir = Path(output_dir) if output_dir else _SKILL_DIR
    skill_folder = base_dir / skill_name

    # 检查是否已存在
    if skill_folder.exists():
        # 不直接覆盖，让调用方决定
        return {
            "ok": False,
            "skill_dir": str(skill_folder),
            "files": [],
            "registered": False,
            "message": f"文件夹已存在: {skill_folder}，请先删除或改名后重试",
        }

    # 创建文件夹
    skill_folder.mkdir(parents=True, exist_ok=False)

    generated_files: list[str] = []

    # 1. 写入 SKILL.md
    skill_md_path = skill_folder / "SKILL.md"
    _write_text(skill_md_path, parsed["skill_md"])
    generated_files.append(f"Skill/{skill_name}/SKILL.md")

    # 2. 写入脚本（如果有）
    if parsed["script_filename"] and parsed["script_content"]:
        script_name = _sanitize_filename(parsed["script_filename"])
        script_path = skill_folder / script_name
        _write_text(script_path, parsed["script_content"])
        generated_files.append(f"Skill/{skill_name}/{script_name}")

    # 3. 写入子文档（如果有）
    for sub in parsed["sub_docs"]:
        if not isinstance(sub, dict):
            continue
        sub_filename = _sanitize_filename(sub.get("filename", "untitled.md"))
        sub_content = sub.get("content", "")
        if sub_content:
            sub_path = skill_folder / sub_filename
            _write_text(sub_path, sub_content)
            generated_files.append(f"Skill/{skill_name}/{sub_filename}")

    # 4. 注册到路由表
    registered = False
    if auto_register:
        registered = _register_to_router(skill_name, parsed["trigger_keywords"])

    # 生成摘要
    file_count = len(generated_files)
    parts = [f"生成 {file_count} 个文件"]
    if parsed["script_filename"]:
        parts.append(f"含脚本 {parsed['script_filename']}")
    if parsed["sub_docs"]:
        parts.append(f"含 {len(parsed['sub_docs'])} 个子文档")
    if registered:
        parts.append("已注册到路由表")
    else:
        parts.append("未注册路由（需手动添加）")

    return {
        "ok": True,
        "skill_dir": str(skill_folder),
        "files": generated_files,
        "registered": registered,
        "message": "、".join(parts),
    }


def _write_text(path: Path, content: str) -> None:
    """以 UTF-8 写入文本文件。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)


def _register_to_router(skill_name: str, keywords: list[str]) -> bool:
    """把新 Skill 追加注册到 skill_router.yaml。

    在 yaml 末尾的 skills 列表里追加一段：
        - path: Skill/{skill_name}/SKILL.md
          triggers:
            keywords:
              - kw1
              - kw2
    """
    if not _ROUTER_YAML.exists():
        return False

    try:
        with open(_ROUTER_YAML, "r", encoding="utf-8") as f:
            content = f.read()

        # 构建要追加的 yaml 片段
        keywords_yaml = "\n".join(f"        - {kw}" for kw in keywords)
        entry = f"""
  # ---------------------------------------------------------------------
  # 技能：{skill_name}（由 SkillGenerator 自动生成）
  # ---------------------------------------------------------------------
  - path: Skill/{skill_name}/SKILL.md
    triggers:
      keywords:
{keywords_yaml}
"""

        # 追加到文件末尾
        with open(_ROUTER_YAML, "a", encoding="utf-8") as f:
            f.write(entry)
        return True
    except OSError:
        return False