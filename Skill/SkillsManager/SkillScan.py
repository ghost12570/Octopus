# -*- coding: utf-8 -*-
"""
SkillScan.py -- Octopus 技能管理器核心模块

职责：
  1. 启动时检查 Skill/ 目录下所有 SKILL.md 是否有更新（时间戳对表）
  2. 若有更新或缓存不存在，则全量扫描并重写 skills_List_cache.json
  3. 对外提供 GetSkillList() 返回可直接塞给 LLM 的技能列表字典
     GetSkillsPromptText() 返回可追加到系统提示词的技能说明文本

对外接口：
  - InitSkillManager()        -> None   初始化（启动时调用一次）
  - GetSkillList()            -> list   获取技能列表（内存缓存，启动时已扫描）
  - GetSkillsPromptText()     -> str    获取可注入系统提示词的技能说明文本
"""

import json
import time
from datetime import datetime
from pathlib import Path

import yaml

from Common.debug_log import debug

# ============================================================
# 常量定义
# ============================================================

# 项目根目录（即当前工作目录，所有相对路径基于此）
PROJECT_ROOT = Path.cwd()

# 技能目录：Skill/
SKILL_DIR = PROJECT_ROOT / "Skill"

# 缓存文件路径：Skill/SkillsManager/skills_List_cache.json
CACHE_FILE = SKILL_DIR / "SkillsManager" / "skills_List_cache.json"

# 排除扫描的子目录（这些目录不是技能，是基础设施）
EXCLUDED_DIRS = {"SkillsManager", "__pycache__"}

# ============================================================
# 全局状态
# ============================================================

# 内存中的技能列表缓存，GetSkillList() 直接返回此变量
_SkillListCache = []


# ============================================================
# 内部函数：YAML Frontmatter 解析
# ============================================================

def _ParseYAMLFrontmatter(file_path):
    """
    解析 SKILL.md 文件开头的 YAML Frontmatter（--- 包裹的区域）。
    
    若文件没有 YAML 头，则回退使用文件夹名作为 name，
    取正文第一行非空文本作为 description。
    
    Args:
        file_path: SKILL.md 的 Path 对象
    
    Returns:
        dict: {"name": str, "description": str}，解析失败时返回 None
    """
    try:
        content = file_path.read_text(encoding="utf-8")
    except Exception as e:
        debug(f"SkillScan: 读取文件失败 {file_path}: {e}", "error")
        return None

    # 检查是否以 YAML Frontmatter 开头（第一行必须是 ---）
    if content.startswith("---"):
        # 找到第二个 --- 作为 YAML 块的结束标记
        end_marker = content.find("\n---", 3)
        if end_marker != -1:
            yaml_block = content[3:end_marker].strip()
            try:
                frontmatter = yaml.safe_load(yaml_block)
                if frontmatter and isinstance(frontmatter, dict):
                    name = frontmatter.get("name", "").strip()
                    description = frontmatter.get("description", "").strip()
                    # name 和 description 都不为空才算有效
                    if name and description:
                        return {"name": name, "description": description}
            except yaml.YAMLError as e:
                debug(f"SkillScan: YAML 解析失败 {file_path}: {e}", "warning")

    # 回退方案：没有 YAML 头或解析失败，从文件夹名和正文提取
    folder_name = file_path.parent.name
    # 取正文第一行非空的、非 --- 的文本作为 description
    description = ""
    for line in content.splitlines():
        stripped = line.strip().strip("#").strip()
        if stripped and stripped != "---":
            description = stripped
            break

    if not description:
        description = f"技能 {folder_name}（无描述信息）"

    debug(f"SkillScan: {folder_name} 缺少 YAML Frontmatter，使用回退方案", "warning")
    return {"name": folder_name, "description": description}


# ============================================================
# 内部函数：全量扫描
# ============================================================

def _ScanAllSkills():
    """
    全量扫描 Skill/ 目录下所有子文件夹中的 SKILL.md，
    提取每个技能的 name、description 和相对路径。
    
    Returns:
        list[dict]: 技能列表，每个元素为 {"name", "description", "path"}
    """
    skills = []

    if not SKILL_DIR.exists():
        debug(f"SkillScan: 技能目录 {SKILL_DIR} 不存在", "warning")
        return skills

    # 遍历 Skill/ 下的每个子目录
    for sub_dir in sorted(SKILL_DIR.iterdir()):
        if not sub_dir.is_dir():
            continue
        # 跳过排除目录
        if sub_dir.name in EXCLUDED_DIRS:
            continue

        skill_md_path = sub_dir / "SKILL.md"
        if not skill_md_path.exists():
            debug(f"SkillScan: 跳过 {sub_dir.name}（无 SKILL.md）", "info")
            continue

        # 解析 YAML Frontmatter
        parsed = _ParseYAMLFrontmatter(skill_md_path)
        if parsed is None:
            continue

        # 计算相对路径（基于 PROJECT_ROOT），统一用正斜杠以兼容跨平台
        relative_path = skill_md_path.relative_to(PROJECT_ROOT).as_posix()

        skills.append({
            "name": parsed["name"],
            "description": parsed["description"],
            "path": relative_path
        })

    return skills


# ============================================================
# 内部函数：缓存读写
# ============================================================

def _WriteCache(skills_list):
    """
    将技能列表写入 skills_List_cache.json，附带元数据。
    
    Args:
        skills_list: list[dict]，由 _ScanAllSkills() 返回
    """
    now_timestamp = time.time()
    now_datetime = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    cache_data = {
        "_meta": {
            "last_updated_timestamp": now_timestamp,
            "last_updated_datetime": now_datetime,
            "total_skills_count": len(skills_list),
            "description": "Octopus 技能池自动缓存文件，大模型可直接阅读 skills 列表了解当前系统具备哪些能力。"
        },
        "skills": skills_list
    }

    # 确保缓存目录存在
    CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)

    try:
        with open(CACHE_FILE, "w", encoding="utf-8") as f:
            json.dump(cache_data, f, ensure_ascii=False, indent=2)
        debug(f"SkillScan: 缓存已写入 {CACHE_FILE}（{len(skills_list)} 个技能）", "info")
    except Exception as e:
        debug(f"SkillScan: 写入缓存失败: {e}", "error")


def _ReadCache():
    """
    读取缓存文件，返回完整的缓存字典。
    
    Returns:
        dict or None: 缓存字典（含 _meta 和 skills），读取失败返回 None
    """
    if not CACHE_FILE.exists():
        return None

    try:
        with open(CACHE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        debug(f"SkillScan: 读取缓存失败: {e}", "warning")
        return None


# ============================================================
# 内部函数：时间戳对表（判断是否需要重新扫描）
# ============================================================

def _NeedRescan():
    """
    通过时间戳对比判断是否需要重新扫描。
    
    判断逻辑（满足任一即返回 True）：
      1. 缓存文件不存在
      2. 缓存文件损坏或 skills 列表为空
      3. 磁盘上 SKILL.md 数量与缓存中技能数量不一致（新增或删除了技能）
      4. 缓存文件的修改时间早于任何 SKILL.md 的修改时间（内容被修改）
    
    Returns:
        bool: True 表示需要重新扫描
    """
    # 缓存不存在，必须扫描
    if not CACHE_FILE.exists():
        debug("SkillScan: 缓存文件不存在，需要全量扫描", "info")
        return True

    cache_mtime = CACHE_FILE.stat().st_mtime

    # 尝试读取缓存，检查完整性
    cache_data = _ReadCache()
    if cache_data is None or not cache_data.get("skills"):
        debug("SkillScan: 缓存为空或损坏，需要全量扫描", "info")
        return True

    # 统计磁盘上有效的 SKILL.md 数量，与缓存中的技能数量对比
    if not SKILL_DIR.exists():
        return False

    disk_skill_count = 0
    for sub_dir in SKILL_DIR.iterdir():
        if not sub_dir.is_dir():
            continue
        if sub_dir.name in EXCLUDED_DIRS:
            continue
        skill_md_path = sub_dir / "SKILL.md"
        if skill_md_path.exists():
            disk_skill_count += 1
            # 同时检查时间戳：是否有比缓存更新的文件
            if skill_md_path.stat().st_mtime > cache_mtime:
                debug(f"SkillScan: 发现更新的文件 {skill_md_path.name}，需要重新扫描", "info")
                return True

    # 数量不匹配（新增或删除了技能目录），需要重扫
    cached_count = len(cache_data.get("skills", []))
    if disk_skill_count != cached_count:
        debug(f"SkillScan: 磁盘技能数({disk_skill_count}) != 缓存技能数({cached_count})，需要重新扫描", "info")
        return True

    return False


# ============================================================
# 内部函数：执行扫描并刷新缓存（带防抖）
# ============================================================

def _RefreshCache(reason="手动触发"):
    """执行全量扫描并刷新缓存文件 + 内存缓存。

    仅在启动时由 InitSkillManager 调用一次（Watchdog 已移除，运行期不再热重载）。
    """
    global _SkillListCache

    debug(f"SkillScan: 开始全量扫描（触发原因: {reason}）", "info")
    skills = _ScanAllSkills()
    _WriteCache(skills)

    # 更新内存缓存
    _SkillListCache = skills
    debug(f"SkillScan: 扫描完成，共 {len(skills)} 个技能已加载到内存", "info")


# ============================================================
# 对外接口
# ============================================================

def InitSkillManager():
    """
    初始化技能管理器（在 Octopus 启动时调用一次）。

    流程：
      1. 检查 Skill/ 目录是否存在，不存在则创建
      2. 时间戳对表：判断是否有 SKILL.md 比缓存更新（检测增删改）
      3. 若需要更新，全量扫描并重写缓存文件
      4. 若缓存已是最新，直接从缓存加载到内存

    Returns:
        None
    """
    global _SkillListCache

    debug("SkillScan: 正在初始化技能管理器...", "info")

    # 确保技能目录存在
    if not SKILL_DIR.exists():
        debug(f"SkillScan: 技能目录 {SKILL_DIR} 不存在，自动创建", "warning")
        SKILL_DIR.mkdir(parents=True, exist_ok=True)

    # 时间戳对表，决定是否重新扫描（仅在启动时检测一次增删改）
    if _NeedRescan():
        _RefreshCache(reason="启动时检查到更新")
    else:
        # 缓存已是最新，直接从文件加载到内存
        cache_data = _ReadCache()
        if cache_data and cache_data.get("skills"):
            _SkillListCache = cache_data["skills"]
            debug(f"SkillScan: 缓存已是最新，直接加载 {len(_SkillListCache)} 个技能到内存", "info")
        else:
            # 缓存读取失败，兜底全量扫描
            _RefreshCache(reason="缓存读取失败，兜底扫描")

    debug("SkillScan: 技能管理器初始化完成", "info")


def GetSkillList():
    """
    获取当前系统挂载的技能列表，可直接塞给 LLM 作为上下文。
    
    返回的是字典列表，每个元素结构为：
        {
            "name": "SkillCreator",
            "description": "当用户想要...",
            "path": "Skill/SkillCreator/SKILL.md"
        }
    
    Returns:
        list[dict]: 技能列表（若未初始化则自动触发一次扫描）
    """
    global _SkillListCache

    # 内存缓存为空（未调用 InitSkillManager，或本进程是 UI 等不初始化的进程）。
    # 优先读磁盘缓存加载到内存——磁盘缓存是进程间共享的，通常已被 Agent 进程写好，
    # 这样可避免每个进程各自全量重扫 + 重写文件（多进程架构下曾因此连续扫描三遍）。
    # 仅当磁盘缓存也读不到时，才兜底全量扫描。
    if not _SkillListCache:
        cache_data = _ReadCache()
        if cache_data and cache_data.get("skills"):
            _SkillListCache = cache_data["skills"]
            debug(f"SkillScan: GetSkillList() 内存缓存为空，已从磁盘缓存加载 {len(_SkillListCache)} 个技能", "info")
        else:
            debug("SkillScan: GetSkillList() 内存与磁盘缓存均空，触发兜底全量扫描", "warning")
            _RefreshCache(reason="GetSkillList 兜底触发")

    return _SkillListCache


def GetSkillsPromptText() -> str:
    """返回可追加到系统提示词末尾的技能说明文本。

    无条件注入：把当前挂载的全部技能列成清单，让 LLM 自主判断何时调用对应能力，
    不再依赖关键词触发。新会话开始时由 _build_system_prompt_with_skills 取一次内存缓存。
    列表为空时返回空串（调用方据此不追加空块）。
    """
    skills = GetSkillList()
    if not skills:
        return ""

    # 转换为绝对路径，帮助 LLM 明确知晓安装目录，解决在非安装目录下执行命令无法定位技能的问题
    install_dir = PROJECT_ROOT.resolve().as_posix()

    lines = [
        "<skills>",
        f"系统安装目录是: {install_dir}（包含系统自带资源、配置与技能脚本）。",
        "当前系统挂载以下技能，你可在需要时调用对应能力（无需关键词触发，按需自主判断）：",
    ]
    for index, skill in enumerate(skills, start=1):
        name = str(skill.get("name") or "").strip()
        desc = str(skill.get("description") or "").strip()
        path = str(skill.get("path") or "").strip()
        # 计算该技能的绝对路径
        abs_path = (PROJECT_ROOT / path).resolve().as_posix()
        lines.append(f"{index}. {name} - {desc}（路径: {abs_path}）")
    lines.append("</skills>")
    return "\n".join(lines)


# ============================================================
# 模块自测入口（直接运行此文件时可验证功能）
# ============================================================
if __name__ == "__main__":
    print("=" * 60)
    print("SkillScan.py 自测")
    print("=" * 60)

    InitSkillManager()

    print(f"\n缓存文件路径: {CACHE_FILE}")
    print(f"技能目录: {SKILL_DIR}")

    skills = GetSkillList()
    print(f"\n共扫描到 {len(skills)} 个技能:")
    print("-" * 60)
    for i, skill in enumerate(skills, 1):
        print(f"  [{i}] {skill['name']}")
        print(f"      描述: {skill['description'][:80]}{'...' if len(skill['description']) > 80 else ''}")
        print(f"      路径: {skill['path']}")
    print("-" * 60)

    print("\n注入系统提示词的技能文本预览:")
    print(GetSkillsPromptText()[:400])