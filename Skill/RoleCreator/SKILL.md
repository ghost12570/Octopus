---
name: RoleCreator
description: 为Octopus创建系统角色(System Prompt)，生成.md角色文件到System目录，可用/role命令切换。触发词：创建角色、新建role、create role、角色创建。
---

# RoleCreator 技能

为 Octopus 创建新的系统角色（System Prompt），生成 `.md` 角色文件到 `System/` 目录，创建后可通过 `/role` 命令切换使用。

## 角色文件是什么

Octopus 的角色文件是存放在 `System/` 目录下的 `.md` 文件，内容作为系统提示词注入会话。
用户通过 `/role` 命令选择角色，UI 会列出 `System/` 下所有文件供上下键选择。
默认角色是 `System/system_prompt.md`。

## 可用工具
- `create_file` -- 创建角色 `.md` 文件到 `System/` 目录。
- `read_file` -- 读取现有角色文件作为格式参考。
- `ask_user_question` -- 当用户描述不够具体时，追问角色定位、语气风格、行为约束等。
- `list_dir` -- 列出 `System/` 下已有角色，避免重名。

## 创建流程
1. **收集需求**：从用户输入中提取角色定位、语气风格、专业领域、行为约束等。信息不足时用 `ask_user_question` 追问（一次最多问 4 个问题）。
2. **查重**：`list_dir(path="System")` 查看已有角色文件，避免重名冲突。
3. **生成内容**：按角色模板结构组织内容（`# role` / `# 环境信息` / `# 守则` / `# 禁止行为` / `# 回复规范` 等分区，按需取舍）。详见模板说明。
4. **写文件**：`create_file(path="System/Role_<角色名>.md", content=...)`。文件名用 `Role_` 前缀 + PascalCase 命名，英文为主。
5. **回读校验**：`read_file` 回读确认文件内容完整无误。
6. **告知用户**：汇报角色文件路径，提示可用 `/role` 命令切换到新角色。

## 关键约束
- **路径用相对路径**：所有路径基于 Octopus 根目录，写 `System/Role_xxx.md`，**不要写绝对路径**。
- **文件名规范**：`Role_` 前缀 + PascalCase 英文名，如 `Role_DataAnalyst.md`、`Role_Translator.md`。避免中文文件名。
- **内容分区**：至少包含 `# role` 分区定义角色身份；其他分区按角色复杂度按需添加。模板见子文档。
- **不要覆盖**：`System/system_prompt.md` 是默认角色，禁止覆盖；创建前检查重名。
- **内容用中文**：角色文件内容使用中文编写（与现有角色文件一致），除非用户明确要求英文。
- **角色要可复用**：写出的提示词要通用、完整，别人拿到也能直接用，不要嵌入临时性或一次性的内容。

## 详细参考
- 角色文件模板与各分区写法说明：[role_template.md](Skill/RoleCreator/role_template.md)
- 各类角色示例（翻译/代码/写作/数据分析等）：[role_examples.md](Skill/RoleCreator/role_examples.md)