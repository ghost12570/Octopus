---
name: GerritInspector
description: 免克隆极速查看Gerrit平台任意提交的代码级Diff，通过SSH Ref Fetch秒级拉取变更。触发词：gerrit代码、查看提交、gerrit diff、gerrit change、分析gerrit。
---

# GerritInspector 技能

本技能专门用于免去全量克隆大仓库的痛苦，利用 SSH 密钥，在秒级时间内精准提取并阅读 Gerrit 平台任意提交（Change）的底层代码级详细改动（Diff/Patchset）。

## 可用工具
- `python_exec` —— 运行临时 Git 拉取脚本（推荐，可控性好）。
- `run_bash_command` —— 执行只读 `ssh` 或是 `git` 命令。

## 使用流程
1. **提取信息**：根据用户提供的 Gerrit 变更号（Change ID/Number）和项目/仓库名。若信息不全，可先通过 SSH query 取得（例如 `ssh -p 29418 <user>@rbcm-gerrit.de.bosch.com gerrit query change:<number> --patch-sets`）。
2. **分析引用（Ref）**：确定目标 Patchset 的特定隐藏 Git 引用。其格式通常为 `refs/changes/<change号后两位>/<change号>/<patchset号>`，例如：
   `refs/changes/68/1242968/1`
3. **轻量 Fetch**：建立临时空 Git 仓库，并使用 SSH 单点 fetch 该引用：
   `git fetch --depth=1 ssh://hyg2szh@rbcm-gerrit.de.bosch.com:29418/<项目绝对路径> <refs/changes/...>`
4. **获取 Diff**：执行 `git show FETCH_HEAD` 或是 `git diff` 读取变动并解析。
5. **安全清理**：分析完毕后，**必须**使用垃圾回收和文件夹清除机制（注意处理 Windows 的只读文件独占/写保护锁），彻底清理临时仓库以防撑爆磁盘。
6. **总结呈递**：提炼关键改动的增删行，幽默风趣地向用户汇报分析结果。

## 注意事项
- **必须先检查 SSH 权限**：确认用户的家目录下配置了能够免密连接 `rbcm-gerrit.de.bosch.com` 的 SSH 私钥。
- **防止连接阻塞**：使用 `subprocess` 调用外部命令时需设置合理的 `timeout`。
- **Windows 只读锁保护**：删除临时 `.git` 文件夹时，由于 Windows 的写保护特性，常遇 `PermissionError`，必须捕获异常并在回调函数里用 `os.chmod` 取消只读后再删除。

## 详细参考
- 底层 SSH 极速拉取算法、Windows 独占解锁代码、错误排查方案，详见子文档：[gerrit_inspect_detail.md](Skill/GerritInspector/gerrit_inspect_detail.md)