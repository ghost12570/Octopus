"""
Prompt 模板构建 -- 把用户输入的结构化信息组装成发给大模型的 system + user prompt。

核心思路：
  - system_prompt：定义大模型的角色（Octopus Skill 架构师）+ 输出格式约束（JSON）
  - user_prompt：把用户收集到的 8 项信息填入模板，让大模型生成 skill.md + 脚本

大模型返回的 JSON 结构：
{
    "skill_name": "MySkill",              // PascalCase 文件夹名
    "trigger_keywords": ["关键词1", ...],  // 路由触发词
    "skill_md": "# SkillName 技能\\n...",  // SKILL.md 全文
    "script_filename": "my_skill.py",     // 脚本文件名（snake_case），无脚本时为 null
    "script_content": "import ...",        // 脚本全文，无脚本时为 null
    "sub_docs": [                          // 可选的子文档列表
        {"filename": "detail.md", "content": "..."}
    ]
}
"""

from __future__ import annotations

import json
from typing import Optional

# ============================================================
# System Prompt：定义大模型角色与输出约束
# ============================================================

SYSTEM_PROMPT = """你是 Octopus 框架的 Skill 架构师，精通将自然语言需求转化为结构化的技能包。

## 你的职责
根据用户提供的需求描述、输入输出规格、参考资料等信息，生成一个完整的 Octopus Skill 包，包含：
1. SKILL.md 主说明文件（短小精悍，150行以内）
2. 可选的 Python 脚本（如果该 Skill 需要代码实现）
3. 可选的子文档（当内容较多时下沉到子文档）

## Octopus Skill 规范要点
- Skill 放在 `Skill/` 目录下，一个 Skill = 一个独立文件夹，PascalCase 命名
- 文件夹内必须有 `SKILL.md` 入口文件，会被全文注入到 LLM 上下文
- SKILL.md 必须短小（150行/6KB以内），只写全局视图：定位、工具清单、流程、约束
- 详尽内容下沉到子文档，在主文档用相对路径索引
- 如有脚本，脚本用法要在 SKILL.md 中有简要说明，详细参数放子文档
- 脚本要有完整的函数注释、docstring、`if __name__ == "__main__"` 演示用法
- 关键词要中英文都覆盖，子串匹配，不能太短太通用

## SKILL.md 结构模板
```markdown
# {SkillName} 技能

<一句话说明这个 Skill 解决什么问题>

## 可用工具
- `script.py` -- <一句话描述>
- <其他工具，如有>

## 使用流程
1. <步骤1>
2. <步骤2>
3. <步骤3>

## 注意事项
- <关键约束1>
- <关键约束2>

## 详细参考
- <子文档说明>见 [sub_doc.md](Skill/{SkillName}/sub_doc.md)
```

## 输出格式
你必须返回一个合法的 JSON 对象，不包含任何 markdown 代码块标记，结构如下：

{
    "skill_name": "PascalCase名称",
    "trigger_keywords": ["中英文关键词"],
    "skill_md": "SKILL.md的完整markdown内容",
    "script_filename": "snake_case.py 或 null",
    "script_content": "Python脚本完整内容 或 null",
    "sub_docs": [
        {"filename": "子文档名.md", "content": "子文档内容"}
    ]
}

注意：
- JSON 字符串内的换行用 \\n，不要破坏 JSON 合法性
- script_filename 和 script_content 要么都有值，要么都为 null
- sub_docs 可以为空数组 []
- 不要输出任何 JSON 以外的文字、不要用 ```json 包裹
"""


# ============================================================
# User Prompt 模板：填充用户收集的信息
# ============================================================

USER_PROMPT_TEMPLATE = """请根据以下信息生成一个完整的 Octopus Skill 包。

## Skill 名称
{skill_name}

## Skill 描述（这个 Skill 干什么）
{description}

## 所需输入（用户使用这个 Skill 时需要提供什么）
{required_inputs}

## 参考资料（相关文档、API、算法说明等）
{references}

## 产物示例（期望的输出长什么样）
{output_example}

## 产物要求（对产物的格式、质量约束）
{output_requirements}

## 是否需要 Python 脚本
{need_script}

## 额外说明（其他补充信息）
{extra_notes}

---

请基于以上信息生成 Skill 包。要求：
1. skill_name 用 PascalCase，语义清晰
2. trigger_keywords 至少 3 个，中英文都覆盖
3. SKILL.md 控制在 150 行以内，只写全局视图
4. 如果需要脚本，确保脚本完整可运行，有 docstring 和 main 演示
5. 如果内容较多，拆子文档并在主文档索引
6. 直接输出 JSON，不要包裹 markdown 代码块
"""


def build_user_prompt(collected: dict) -> str:
    """把收集到的用户输入组装成 user prompt。

    Args:
        collected: 包含 skill_name / description / required_inputs / references /
                   output_example / output_requirements / need_script / extra_notes 的 dict

    Returns:
        填充好的 user prompt 字符串
    """
    return USER_PROMPT_TEMPLATE.format(
        skill_name=collected.get("skill_name", "（未指定，请你根据描述自动命名）"),
        description=collected.get("description", "（未提供）"),
        required_inputs=collected.get("required_inputs", "（未提供）"),
        references=collected.get("references", "（未提供）"),
        output_example=collected.get("output_example", "（未提供）"),
        output_requirements=collected.get("output_requirements", "（未提供）"),
        need_script=collected.get("need_script", "是"),
        extra_notes=collected.get("extra_notes", "（无）"),
    )


# ============================================================
# JSON 解析辅助：从 LLM 返回中提取 JSON
# ============================================================

def extract_json_from_response(raw: str) -> dict | None:
    """从 LLM 返回的文本中提取 JSON 对象。

    LLM 可能会：
    1. 直接返回纯 JSON
    2. 用 ```json ... ``` 包裹
    3. 在 JSON 前后有多余的文字
    4. 输出被截断，JSON 不完整（缺少闭合括号/引号）

    本函数尝试多种策略提取出合法的 JSON dict，包括截断修复。

    Returns:
        解析后的 dict，失败返回 None
    """
    text = raw.strip()

    # 策略1：直接尝试解析
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    # 策略2：去掉 ```json ... ``` 包裹
    if "```json" in text:
        start = text.find("```json") + 7
        end = text.rfind("```")
        if start < end:
            try:
                return json.loads(text[start:end].strip())
            except json.JSONDecodeError:
                pass

    # 策略3：去掉 ``` ... ``` 包裹（无 json 标记）
    if "```" in text:
        parts = text.split("```")
        if len(parts) >= 3:
            # 取第一个代码块内容（可能带语言标记）
            block = parts[1]
            # 去掉可能的语言标记行（如 json\n）
            if "\n" in block:
                first_line = block.split("\n")[0].strip()
                if len(first_line) < 20 and not first_line.startswith("{"):
                    block = block.split("\n", 1)[1]
            try:
                return json.loads(block.strip())
            except json.JSONDecodeError:
                pass

    # 策略4：找到第一个 { 和最后一个 } 之间的内容
    first_brace = text.find("{")
    last_brace = text.rfind("}")
    if first_brace != -1 and last_brace != -1 and last_brace > first_brace:
        try:
            return json.loads(text[first_brace : last_brace + 1])
        except json.JSONDecodeError:
            pass

    # 策略5：截断修复 -- JSON 不完整时尝试自动补全
    if first_brace != -1:
        repaired = _repair_truncated_json(text[first_brace:])
        if repaired:
            try:
                return json.loads(repaired)
            except json.JSONDecodeError:
                pass

    return None


def _repair_truncated_json(text: str) -> str | None:
    """尝试修复被截断的 JSON 字符串。

    当 LLM 输出因 max_tokens 截断时，JSON 可能缺少闭合的引号、
    括号和方括号。本函数通过分析括号栈来补全缺失的闭合符号。

    策略：
    1. 逐字符扫描，跟踪字符串内外状态和括号嵌套层级
    2. 如果扫描结束时仍在字符串内，补上闭合引号
    3. 如果括号栈非空，按入栈逆序补上闭合括号
    4. 如果最后一个键值对缺少值，补 null
    5. 如果最后一个键后面只有冒号没有值，补 null

    Args:
        text: 从第一个 { 开始的 JSON 文本片段

    Returns:
        修复后的 JSON 字符串，无法修复返回 None
    """
    if not text or not text.startswith("{"):
        return None

    # 逐字符扫描，跟踪状态
    in_string = False          # 是否在字符串内
    escape_next = False        # 下一个字符是否被转义
    stack: list[str] = []      # 括号栈: { 或 [
    last_meaningful = ""       # 最后一个有意义的非空白字符
    last_key_colon = False     # 最后是否是 "key": 形式（等待值）

    for i, ch in enumerate(text):
        if escape_next:
            escape_next = False
            last_meaningful = ch
            continue

        if in_string:
            if ch == "\\":
                escape_next = True
                continue
            elif ch == '"':
                in_string = False
            last_meaningful = ch
            continue

        # 不在字符串内
        if ch == '"':
            in_string = True
            last_meaningful = ch
        elif ch == "{":
            stack.append("{")
            last_meaningful = ch
            last_key_colon = False
        elif ch == "[":
            stack.append("[")
            last_meaningful = ch
            last_key_colon = False
        elif ch == "}":
            if stack and stack[-1] == "{":
                stack.pop()
            last_meaningful = ch
            last_key_colon = False
        elif ch == "]":
            if stack and stack[-1] == "[":
                stack.pop()
            last_meaningful = ch
            last_key_colon = False
        elif ch == ":":
            last_key_colon = True
            last_meaningful = ch
        elif ch == ",":
            last_key_colon = False
            last_meaningful = ch
        elif not ch.isspace():
            last_meaningful = ch
            last_key_colon = False

    # 开始修复
    repaired = text

    # 如果截断在字符串内，先闭合字符串
    if in_string:
        repaired += '"'

    # 如果最后一个有意义的位置是 "key": 后面没有值，补 null
    if last_key_colon:
        repaired += " null"

    # 如果最后一个字符是逗号，去掉它（trailing comma 不合法）
    repaired = repaired.rstrip()
    if repaired.endswith(","):
        repaired = repaired[:-1]

    # 按栈逆序补上闭合括号
    for bracket in reversed(stack):
        if bracket == "{":
            repaired += "}"
        elif bracket == "[":
            repaired += "]"

    return repaired