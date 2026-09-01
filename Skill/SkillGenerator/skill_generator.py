#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
SkillGenerator -- Octopus Skill 自动生成器主入口。

执行后通过交互式命令行逐步收集用户需求信息，
调用大模型生成完整的 Skill 包（SKILL.md + 脚本 + 子文档），
并自动注册到路由表。

用法:
    python Skill/SkillGenerator/skill_generator.py

流程:
    1. 检查/选择大模型配置
    2. 逐步收集 8 项需求信息（名称/描述/输入/参考/示例/要求/脚本/备注）
    3. 构建 Prompt -> 调用大模型 -> 解析 JSON
    4. 预览生成结果 -> 确认后写入磁盘
    5. 自动注册到 skill_router.yaml
"""

from __future__ import annotations

import os
import sys
import json
import time

# 确保项目根目录在 sys.path 中（独立运行时需要）
_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from Tools.color import Color
from Skill.SkillGenerator.llm_client import (
    load_model_config,
    list_available_models,
    get_current_model_name,
    call_llm,
)
from Skill.SkillGenerator.prompts import (
    SYSTEM_PROMPT,
    build_user_prompt,
    extract_json_from_response,
)
from Skill.SkillGenerator.generator import (
    parse_llm_response,
    generate_skill_package,
)


# ============================================================
# 终端输出辅助
# ============================================================

def print_banner():
    """打印启动横幅。"""
    banner = f"""
{Color.CYAN}{'=' * 60}
{Color.BOLD}  ╔═══════════════════════════════════════════════════════╗
  ║          🛠  Octopus Skill Generator  🛠               ║
  ║         交互式技能包自动生成器                          ║
  ╚═══════════════════════════════════════════════════════╝{Color.RESET}
{Color.CYAN}{'=' * 60}{Color.RESET}
"""
    print(banner)


def print_step(num: int, title: str):
    """打印步骤标题。"""
    print(f"\n{Color.YELLOW}{Color.BOLD}{'─' * 50}{Color.RESET}")
    print(f"{Color.YELLOW}{Color.BOLD}  [{num}] {title}{Color.RESET}")
    print(f"{Color.YELLOW}{'─' * 50}{Color.RESET}")


def print_info(msg: str):
    print(f"{Color.CYAN}  ℹ  {msg}{Color.RESET}")


def print_ok(msg: str):
    print(f"{Color.GREEN}  ✓  {msg}{Color.RESET}")


def print_warn(msg: str):
    print(f"{Color.YELLOW}  ⚠  {msg}{Color.RESET}")


def print_error(msg: str):
    print(f"{Color.RED}  ✗  {msg}{Color.RESET}")


def print_dim(msg: str):
    print(f"{Color.DARK_WHITE}  {msg}{Color.RESET}")


# ============================================================
# 输入辅助
# ============================================================

def input_multiline(prompt: str, placeholder: str = "") -> str:
    """多行输入，输入空行结束。

    用户可以输入多行文本，按两次回车（空行）表示结束。
    """
    print(f"\n{Color.GREEN}{prompt}{Color.RESET}")
    if placeholder:
        print_dim(f"  （{placeholder}）")
    print_dim("  输入完成后按回车留空行结束 ↓")

    lines = []
    while True:
        try:
            line = input(f"  {Color.DARK_CYAN}>{Color.RESET} ")
        except EOFError:
            break
        if line.strip() == "" and len(lines) > 0:
            break
        if line.strip() == "" and len(lines) == 0:
            # 允许跳过可选项
            break
        lines.append(line)

    return "\n".join(lines).strip()


def input_single(prompt: str, default: str = "") -> str:
    """单行输入。"""
    suffix = f" {Color.DARK_WHITE}[{default}]{Color.RESET}" if default else ""
    try:
        val = input(f"  {Color.GREEN}{prompt}{suffix}{Color.RESET}\n  {Color.DARK_CYAN}>{Color.RESET} ")
    except EOFError:
        val = ""
    return val.strip() or default


def input_confirm(prompt: str, default: bool = True) -> bool:
    """确认输入，返回 True/False。"""
    hint = "Y/n" if default else "y/N"
    try:
        val = input(f"  {Color.GREEN}{prompt} {Color.DARK_WHITE}[{hint}]{Color.RESET}\n  {Color.DARK_CYAN}>{Color.RESET} ")
    except EOFError:
        val = ""
    val = val.strip().lower()
    if not val:
        return default
    return val in ("y", "yes", "是")


def input_choice(prompt: str, options: list[str], default: int = 0) -> int:
    """选择输入，返回选中的索引。"""
    print(f"\n  {Color.GREEN}{prompt}{Color.RESET}")
    for i, opt in enumerate(options):
        marker = f"{Color.YELLOW}►" if i == default else " "
        print(f"    {marker} [{i + 1}] {opt}{Color.RESET}")
    try:
        val = input(f"  {Color.DARK_CYAN}>{Color.RESET} ")
    except EOFError:
        val = ""
    val = val.strip()
    if not val:
        return default
    try:
        idx = int(val) - 1
        if 0 <= idx < len(options):
            return idx
    except ValueError:
        pass
    return default


# ============================================================
# 交互式收集流程
# ============================================================

def check_model_config() -> bool:
    """检查大模型配置是否可用。"""
    cfg = load_model_config()
    if not cfg:
        print_error("无法读取模型配置：config.json 不存在或格式错误")
        print_info(f"配置文件路径: {os.path.join(_PROJECT_ROOT, 'config', 'config.json')}")
        print_warn("请先确保 Octopus 主项目配置正常，或手动指定模型参数")
        return False

    model_name = get_current_model_name()
    model_id = cfg.get("model", "未知")
    base_url = cfg.get("base_url", "未知")

    print_ok(f"当前模型: {Color.BOLD}{model_name}{Color.RESET}  ({model_id})")
    print_dim(f"API 地址: {base_url}")
    return True


def collect_user_input() -> dict:
    """逐步收集用户需求信息，返回结构化 dict。"""
    collected = {}

    # [1] Skill 名称
    print_step(1, "Skill 名称")
    print_info("用 PascalCase 命名，如 CanDecoder、ArxmlSplit、SolidModeling")
    print_dim("如果不确定，留空让大模型根据描述自动命名")
    name = input_single("请输入 Skill 名称（可选）")
    collected["skill_name"] = name if name else "（请你根据描述自动命名，用 PascalCase）"

    # [2] Skill 描述
    print_step(2, "Skill 描述")
    print_info("用自然语言描述这个 Skill 要解决什么问题、做什么事")
    desc = input_multiline(
        "请描述这个 Skill 的功能：",
        placeholder="例如：把 CAN 报文 hex 数据按 DBC 文件定义解码成物理值信号表"
    )
    while not desc:
        print_warn("描述不能为空，这是生成 Skill 的核心依据")
        desc = input_multiline("请描述这个 Skill 的功能：", placeholder="这个 Skill 干什么...")
    collected["description"] = desc

    # [3] 所需输入
    print_step(3, "所需输入")
    print_info("用户使用这个 Skill 时需要提供什么输入？文件路径？数据格式？")
    inputs = input_multiline(
        "请描述所需输入：",
        placeholder="例如：1. DBC 文件路径  2. CAN 报文 hex 列表  3. 可选的信号过滤条件"
    )
    collected["required_inputs"] = inputs if inputs else "（未提供，请根据描述推断）"

    # [4] 参考资料
    print_step(4, "参考资料")
    print_info("相关的文档链接、API 说明、算法描述、文件格式规范等")
    refs = input_multiline(
        "请提供参考资料（可选）：",
        placeholder="例如：DBC 格式参考 https://...  或  ARXML 规范 r4.0"
    )
    collected["references"] = refs if refs else "（未提供）"

    # [5] 产物示例
    print_step(5, "产物示例")
    print_info("期望的输出长什么样？贴一段示例输出或描述产物形态")
    example = input_multiline(
        "请描述或粘贴产物示例（可选）：",
        placeholder="例如：输出 CSV 表格，列为 [信号名, 物理值, 单位, 时间戳]"
    )
    collected["output_example"] = example if example else "（未提供）"

    # [6] 产物要求
    print_step(6, "产物要求")
    print_info("对产物的格式、质量、边界条件的约束")
    reqs = input_multiline(
        "请描述产物要求（可选）：",
        placeholder="例如：1. 支持 UTF-8 编码  2. 缺失信号标注 N/A  3. 输出目录不存在则自动创建"
    )
    collected["output_requirements"] = reqs if reqs else "（未提供）"

    # [7] 是否需要脚本
    print_step(7, "是否需要 Python 脚本")
    idx = input_choice(
        "这个 Skill 是否需要生成 Python 脚本？",
        ["需要 -- 生成完整可运行的 .py 脚本",
         "不需要 -- 只生成 SKILL.md 说明文档（纯知识/流程类 Skill）"],
        default=0
    )
    collected["need_script"] = "是" if idx == 0 else "否"

    # [8] 额外说明
    print_step(8, "额外说明")
    print_info("任何其他补充信息，如特殊依赖、性能要求、注意事项等")
    extra = input_multiline(
        "其他补充信息（可选）：",
        placeholder="例如：需要支持大文件流式处理，内存不超过 500MB"
    )
    collected["extra_notes"] = extra if extra else "（无）"

    return collected


def preview_collected(collected: dict) -> bool:
    """预览收集到的信息，让用户确认。"""
    print_step("预览", "需求信息确认")
    print(f"\n  {Color.BOLD}Skill 名称:{Color.RESET}    {collected['skill_name']}")
    print(f"  {Color.BOLD}描述:{Color.RESET}          {collected['description'][:80]}{'...' if len(collected['description']) > 80 else ''}")
    print(f"  {Color.BOLD}所需输入:{Color.RESET}      {collected['required_inputs'][:80]}{'...' if len(collected['required_inputs']) > 80 else ''}")
    print(f"  {Color.BOLD}参考资料:{Color.RESET}      {collected['references'][:60]}{'...' if len(collected['references']) > 60 else ''}")
    print(f"  {Color.BOLD}产物示例:{Color.RESET}      {collected['output_example'][:60]}{'...' if len(collected['output_example']) > 60 else ''}")
    print(f"  {Color.BOLD}产物要求:{Color.RESET}      {collected['output_requirements'][:60]}{'...' if len(collected['output_requirements']) > 60 else ''}")
    print(f"  {Color.BOLD}需要脚本:{Color.RESET}      {collected['need_script']}")
    print(f"  {Color.BOLD}额外说明:{Color.RESET}      {collected['extra_notes'][:60]}{'...' if len(collected['extra_notes']) > 60 else ''}")

    return input_confirm("\n以上信息正确吗？确认后将调用大模型生成 Skill 包", default=True)


# ============================================================
# 生成流程
# ============================================================

def call_llm_with_spinner(system_prompt: str, user_prompt: str) -> tuple[str, str | None]:
    """调用大模型，带等待提示和截断自动续写。"""
    print(f"\n  {Color.CYAN}⏳ 正在调用大模型生成 Skill 包，请耐心等待...{Color.RESET}")
    print_dim("（生成可能需要 30~180 秒，如果输出较长会自动续写）")

    start = time.time()
    content, error = call_llm(
        system_prompt, user_prompt,
        max_tokens=16384, temperature=0.7, timeout=180,
    )
    elapsed = time.time() - start

    if error:
        print_error(f"大模型调用失败（耗时 {elapsed:.1f}s）: {error}")
        return "", error
    else:
        print_ok(f"大模型响应完成（耗时 {elapsed:.1f}s，输出 {len(content)} 字符）")
        return content, None


def preview_generated(parsed: dict) -> bool:
    """预览大模型生成的 Skill 结构，让用户确认是否写入磁盘。"""
    print_step("预览", "生成结果预览")

    print(f"\n  {Color.BOLD}Skill 名称:{Color.RESET}      {parsed['skill_name']}")
    print(f"  {Color.BOLD}触发关键词:{Color.RESET}      {', '.join(parsed['trigger_keywords'])}")
    print(f"  {Color.BOLD}SKILL.md:{Color.RESET}        {len(parsed['skill_md'])} 字符 / ~{len(parsed['skill_md'].splitlines())} 行")

    if parsed["script_filename"]:
        print(f"  {Color.BOLD}脚本文件:{Color.RESET}        {parsed['script_filename']} ({len(parsed['script_content'])} 字符)")
    else:
        print(f"  {Color.BOLD}脚本文件:{Color.RESET}        无")

    if parsed["sub_docs"]:
        for sub in parsed["sub_docs"]:
            fname = sub.get("filename", "?")
            clen = len(sub.get("content", ""))
            print(f"  {Color.BOLD}子文档:{Color.RESET}          {fname} ({clen} 字符)")
    else:
        print(f"  {Color.BOLD}子文档:{Color.RESET}          无")

    # 预览 SKILL.md 前 30 行
    print(f"\n  {Color.DARK_CYAN}── SKILL.md 预览（前30行）──{Color.RESET}")
    md_lines = parsed["skill_md"].splitlines()
    for line in md_lines[:30]:
        print(f"  {Color.DARK_WHITE}{line}{Color.RESET}")
    if len(md_lines) > 30:
        print_dim(f"  ...（还有 {len(md_lines) - 30} 行）")

    return input_confirm("\n是否将生成的 Skill 包写入磁盘？", default=True)


def write_to_disk(parsed: dict, output_dir: str | None, auto_register: bool) -> bool:
    """把生成的 Skill 写入磁盘并注册。"""
    print_step("写入", "生成文件 & 注册路由")

    result = generate_skill_package(parsed, output_dir=output_dir, auto_register=auto_register)

    if not result["ok"]:
        print_error(result["message"])
        return False

    print_ok(result["message"])
    print_info(f"Skill 目录: {result['skill_dir']}")

    print(f"\n  {Color.BOLD}生成的文件:{Color.RESET}")
    for f in result["files"]:
        print(f"    {Color.GREEN}• {f}{Color.RESET}")

    if result["registered"]:
        print_ok(f"已自动注册到 Skill/Router/skill_router.yaml")
    else:
        print_warn("未能自动注册到路由表，请手动在 skill_router.yaml 中添加")

    return True


# ============================================================
# 主流程
# ============================================================

def main():
    """主入口：交互式生成 Skill 包。"""
    print_banner()

    # 1. 检查模型配置
    print_step(0, "环境检查")
    if not check_model_config():
        print_warn("模型配置不可用，但你可以继续——稍后在生成时会让你手动输入 API 信息")
        manual = input_confirm("是否手动输入大模型 API 配置？", default=False)
        if manual:
            manual_api_key = input_single("API Key")
            manual_base_url = input_single("Base URL", "http://localhost:8000/v1")
            manual_model = input_single("模型 ID", "gpt-4o")
            # 通过闭包传递手动配置
            _run_with_manual_config(manual_api_key, manual_base_url, manual_model)
            return
        else:
            print_error("没有可用的模型配置，无法继续")
            return

    # 2. 收集用户输入
    collected = collect_user_input()

    # 3. 预览确认
    if not preview_collected(collected):
        print_warn("已取消，重新开始输入")
        collected = collect_user_input()
        if not preview_collected(collected):
            print_warn("再次取消，退出")
            return

    # 4. 构建 Prompt 并调用大模型
    user_prompt = build_user_prompt(collected)
    print_dim(f"\n  Prompt 总长度: {len(user_prompt)} 字符")

    content, error = call_llm_with_spinner(SYSTEM_PROMPT, user_prompt)
    if error:
        print_error("生成失败，请检查模型配置后重试")
        return

    # 5. 解析 JSON
    print_info("正在解析大模型返回的 JSON...")
    raw_json = extract_json_from_response(content)
    if not raw_json:
        print_error("无法从大模型返回中提取合法 JSON")
        print_dim(f"大模型返回总长度: {len(content)} 字符")
        print_dim("大模型原始返回（前500字符）:")
        print(f"  {Color.DARK_WHITE}{content[:500]}...{Color.RESET}")
        print_dim("...（最后200字符）:")
        print(f"  {Color.DARK_WHITE}...{content[-200:]}{Color.RESET}")
        print_warn("可能原因：模型输出被截断或返回了非 JSON 格式")
        print_warn("已尝试自动续写和截断修复，但仍无法解析。请重试或换用输出能力更强的模型。")
        return

    try:
        parsed = parse_llm_response(raw_json)
    except ValueError as e:
        print_error(f"JSON 校验失败: {e}")
        return

    print_ok("JSON 解析成功")

    # 6. 预览生成结果
    if not preview_generated(parsed):
        print_warn("已取消写入，Skill 包未生成")
        return

    # 7. 选择输出目录
    output_dir_choice = input_choice(
        "选择输出目录：",
        [f"项目默认 Skill 目录 ({os.path.join(_PROJECT_ROOT, 'Skill')})",
         "自定义目录"],
        default=0
    )
    output_dir = None
    if output_dir_choice == 1:
        output_dir = input_single("请输入输出目录的绝对路径")

    # 8. 是否自动注册路由
    auto_register = input_confirm("是否自动注册到 skill_router.yaml？", default=True)

    # 9. 写入磁盘
    success = write_to_disk(parsed, output_dir, auto_register)

    # 10. 完成
    if success:
        print(f"\n{Color.GREEN}{Color.BOLD}{'=' * 60}{Color.RESET}")
        print(f"{Color.GREEN}{Color.BOLD}  🎉 Skill 包生成完成！{Color.RESET}")
        print(f"{Color.GREEN}{Color.BOLD}{'=' * 60}{Color.RESET}")
        print_info(f"Skill 名称: {parsed['skill_name']}")
        print_info(f"触发关键词: {', '.join(parsed['trigger_keywords'])}")
        print_dim("\n下一步建议:")
        print_dim("  1. 检查 SKILL.md 内容是否符合预期")
        print_dim("  2. 如有脚本，用 python_exec 工具测试脚本可运行性")
        print_dim("  3. 重启 Octopus 或重新加载路由，使新 Skill 生效")
        print_dim("  4. 用触发关键词测试是否正确命中")

    # 是否继续生成下一个
    print()
    if input_confirm("\n是否继续生成另一个 Skill？", default=False):
        main()
    else:
        print(f"\n{Color.CYAN}  再见！👋{Color.RESET}\n")


def _run_with_manual_config(api_key: str, base_url: str, model: str):
    """使用手动输入的配置运行生成流程。"""
    collected = collect_user_input()

    if not preview_collected(collected):
        print_warn("已取消")
        return

    user_prompt = build_user_prompt(collected)
    print_dim(f"\n  Prompt 总长度: {len(user_prompt)} 字符")

    # 用手动配置调用
    print(f"\n  {Color.CYAN}⏳ 正在调用大模型...{Color.RESET}")
    start = time.time()
    content, error = call_llm(
        SYSTEM_PROMPT,
        user_prompt,
        api_key=api_key,
        base_url=base_url,
        model=model,
        max_tokens=16384,
        timeout=180,
    )
    elapsed = time.time() - start

    if error:
        print_error(f"调用失败（{elapsed:.1f}s）: {error}")
        return
    print_ok(f"响应完成（{elapsed:.1f}s）")

    raw_json = extract_json_from_response(content)
    if not raw_json:
        print_error("无法提取 JSON")
        print(f"  {Color.DARK_WHITE}{content[:500]}...{Color.RESET}")
        return

    try:
        parsed = parse_llm_response(raw_json)
    except ValueError as e:
        print_error(f"校验失败: {e}")
        return

    print_ok("解析成功")

    if not preview_generated(parsed):
        print_warn("已取消")
        return

    auto_register = input_confirm("是否自动注册到 skill_router.yaml？", default=True)
    write_to_disk(parsed, None, auto_register)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print(f"\n\n{Color.YELLOW}  用户中断，退出。{Color.RESET}\n")
        sys.exit(0)