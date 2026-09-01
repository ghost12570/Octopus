---
name: CDiskCleaner
description: Windows C 盘空间扫描与清理建议。当用户说"磁盘满了"、"空间不足"、"清理C盘"、"扫描磁盘占用"、"哪些可以删"、"释放空间"时触发。只负责扫描分析并输出清理建议报告，默认不执行任何删除操作，删除需用户明确授权。
---

# CDiskCleaner 技能 🧹

扫描 Windows C 盘空间占用，定位大文件/大目录，输出分级清理建议报告。
**核心原则：默认只读分析，绝不擅自删除，所有清理操作必须用户确认后才执行。**

## 可用工具
- `python_exec` -- 执行 Python 脚本进行磁盘空间测算与目录遍历。
- `run_bash_command` -- 辅助获取系统级信息（如 `dir`、`wmic`）。
- `ask_user_question` -- 需要用户确认删除操作时提问。

## 使用流程

### 模式 A：仅扫描（默认）
1. **获取整体空间**：用 `shutil.disk_usage()` 获取 C 盘（及其他盘）总/已用/剩余空间。
2. **扫描用户目录一级子项**：遍历 `C:\Users\<用户名>` 下所有一级文件夹，计算大小并降序排列（对深度 > 3 的目录剪枝防超时）。
3. **扫描常见缓存目录**：针对性探测以下高概率占空间的路径（限制深度 ≤ 2）：
   - `AppData\Local\Temp`（Windows 临时文件）
   - `AppData\Local\CrashDumps`（崩溃转储）
   - `AppData\Local\Pip\cache`（Pip 缓存）
   - `AppData\Local\Microsoft\Windows\INetCache`（浏览器缓存）
   - `Downloads`、`Desktop`
   - 用户目录下的隐藏工具缓存（`.vscode`、`.cursor`、`.claude`、`.conda` 等）
4. **输出分级报告**（见下方格式），明确标注"只做了扫描，未执行任何删除"。

### 模式 B：执行清理（需用户明确授权）
1. 先完成模式 A 的扫描。
2. 用 `ask_user_question` 让用户逐项确认要清理的项目。
3. 仅对用户明确勾选的项目执行删除（`shutil.rmtree` / `os.remove`）。
4. 清理后再次扫描确认释放空间。

## 报告格式
```
🚨 C 盘整体状态：总量 / 已用 / 剩余（百分比）
📊 Top 占用排行：表格（目录名 + 大小 + 一句话说明）
🧹 清理建议：
  ✅ 第一梯队（安全可清）：项目 + 大小 + 路径
  ⚠️ 第二梯队（需确认）：项目 + 大小 + 路径 + 风险提示
  🔍 第三梯队（建议关注）：方向性建议
💡 额外建议：WizTree/磁盘清理/OneDrive 释放空间等
```

## 关键约束
- **禁止在用户未明确授权时执行任何 delete/move 操作**。
- 扫描大目录时必须限制深度（建议 max_depth=3），防止超时。
- `python_exec` 超时上限 30s，对超大数据量应分多次扫描或降低深度。
- 报告末尾必须声明"本次未执行任何删除操作"（除非用户已授权清理）。

## 详细参考
- 完整缓存路径列表与清理策略见 [cleanup_guide.md](Skill/CDiskCleaner/cleanup_guide.md)