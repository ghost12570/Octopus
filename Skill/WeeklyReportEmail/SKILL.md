---
name: WeeklyReportEmail
description: 将用户的周报Excel内容总结并精简格式化为正式的邮件正文，输出为同目录下的Markdown文件。当用户提供周报Excel路径要求"写周报"或"生成周报邮件"时使用。
---

# WeeklyReportEmail 技能

该技能用于将用户的周报 Excel 格式内容提取、精简总结，并排版为正式且适合作为邮件正文发出的 Markdown 文件。

## 可用工具
- `spreadsheet` -- 使用 preview 动作读取 Excel 文件内容。
- `create_file` -- 在同目录下创建/覆盖生成的 Markdown 文件。

## 使用流程
1. 获取输入：确认用户提供的周报 Excel 绝对路径。
2. 读取内容：使用 `spreadsheet` 工具的 preview 动作读取该 Excel 文件的内容。
3. 分析与精简总结：
   - 提取表格中的汇报周期、This Week 和 Next Week。
   - 对内容进行高度精简，剔除冗长描述，只保留核心任务和产出。
4. 格式排版要求：
   - 语气要求正式、专业，绝对不能使用任何表情符号（Emoji）。
   - 排版上使用空格缩进或序号，严禁使用 Markdown 的无序列表星号（* 或 -）。
   - 内容布局要清晰，适合直接粘贴至邮件而不依赖 Markdown 渲染器。
5. 生成文件：使用 `create_file` 将内容保存为 `Email_WeeklyReport_xxx.md`。

## 注意事项
- 内容必须经过大模型的提炼和精简，不能将 Excel 的内容直接原封不动地复制粘贴。
- 确保没有星号和表情符号。
- 邮件需包含正式的称呼、本周工作摘要、下周计划和规范的落款。
- 邮件首行需加上主题（Subject），格式类似于 `Subject: Weekly Report HaiwangYang-YYYY/MM/DD-MM/DD`。
- 在落款（Best Regards）之前，需统一加上一句：“详细信息请见附件。”