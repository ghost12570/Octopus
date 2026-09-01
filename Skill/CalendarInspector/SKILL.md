---
name: CalendarInspector
description: 本地 Outlook 日程及会议检查工具，支持查询今天、明天、昨天或指定日期的会议，获取会议主题、时间、地点、组织者以及 Teams/Webex/Zoom 的加入会议链接。触发词：今天有会议不、明天有会吗、查一下日程、看看我的会议、会议、日程、Outlook日历。
---

# CalendarInspector 技能 📅✨

本技能用于自动检测和提取用户的 Outlook 日历会议日程，不仅支持动态日期，还能智能提取邮件正文中隐藏的 Microsoft Teams、Cisco Webex、Zoom 等在线会议直达链接。

## 适用场景 🚀
当用户提到以下任何一个类似意图时，可自动触发本技能：
- “今天有会议不？”
- “明天有哪些会？”
- “帮我查一下 2026-08-25 的日程”
- “看下我的会议且提取会议链接”

## 核心功能与工作流程 🛠️
1. **解析日期**：根据用户问题，推断出目标日期（默认 `today`，或 `tomorrow`，`yesterday`，或者是具体的 `YYYY-MM-DD` 格式）。
2. **提取会议直达链接**：智能解析 Outlook 邮件正文，屏蔽无用的系统帮助和拨入链接，精准提取真正的 **在线会议 Join URL**。
3. **运行脚本**：使用 `python_exec` 工具执行技能目录下的 `get_meetings.py` 脚本：
   - 默认查询：`python get_meetings.py` (即查询今天)
   - 查询特定日期：`python get_meetings.py --date 2026-08-21`
   - 查询 JSON 格式：`python get_meetings.py --json`
4. **输出呈现**：脚本已经内置了精美的 Markdown 渲染，直接将输出返回给用户，包含直达会议超链接。

## 目录结构 📁
- 核心路径：`C:/Users/HYG2SZH/Desktop/My/MyTool/Octopus/Skill/CalendarInspector`
- 核心主文件：
  - `SKILL.md` (本说明文档)
  - `get_meetings.py` (Python Outlook 日程提取及链接解析核心脚本)

## 开发者与维护指南 💻
- 本脚本依赖于本地 `pywin32` (运行在虚拟环境中 `win32com.client`)。
- 正则匹配主要支持 Teams、Webex 以及 Zoom。如需扩展其他会议平台（如腾讯会议、飞书会议），可直接在 `get_meetings.py` 中的 `extract_meeting_link` 加入对应的 URL 正则模式。