---
name: CodeCommit
description: 提交代码到Git，自动bump版本号、规范commit message、安全检查并推送。触发词：提交代码、commit、push、推代码、升版本、git提交。
---

# CodeCommit 技能

把当前工作区的代码改动安全地提交到 Git，提交前自动 bump 版本号并校验提交内容。
工具 `git_ops` 已接入 MainToolCall，本 Skill 指导提交流程、版本号规则与避坑点。

## 可用工具
- `git_ops` -- 结构化 Git 操作（优先）。传 `action`（status/diff/add/commit/pull/push/log/branch/...）+ 参数，返回 JSON `{"ok":...,"stdout":...}`。白名单内操作安全，force push 需 `allow_dangerous=true`。
- `run_bash_command` -- 回退方案。仅当 git_ops 不够用（如 rebase/cherry-pick/merge 等未封装的 action）时使用，且必须是只读命令。
- `read_file` / `edit_file` -- bump 版本号时读写 VERSION 文件（注意：bump 用 edit_file，不是 git_ops，git_ops 没有 "bump" action）。

## 提交流程
1. **查改动**：`git_ops(action="status", path="<项目根>")` 看工作区状态；`git_ops(action="diff", path=...)` 看具体改动。
2. **bump 版本号**：`read_file` 读项目根的 VERSION 文件取当前版本 -> 按本次改动类型决定新版本（规则见 versioning.md）-> `edit_file` 把 VERSION 改成新版本号。VERSION 随本次改动一起提交。
3. **定提交范围**：确认哪些文件该提交。只提交本次相关的源码 + VERSION，**排除**敏感文件与临时产物（见注意事项）。
4. **暂存**：`git_ops(action="add", path=..., files=[...])` 精确暂存；或确认全部改动后 `files` 留空走 `add -A`（慎用）。
5. **提交**：`git_ops(action="commit", path=..., message="<规范 message>")`。message 须含类型前缀 + 简述，详见 versioning.md。
6. **推送**：`git_ops(action="pull", path=..., ref="origin <分支>")` 先拉取（--ff-only，有分叉会失败需人工处理）-> `git_ops(action="push", path=..., ref="origin <分支>")`。push 必须设 `allow_dangerous=true` 且先跟用户确认，最后push时必须总结这次提交变更点、ommit message、版本号，之后必须调用ask_user_question工具和用户确认后才能提交。
7. **push验证**：push后必须验证是否成功。

## 注意事项（重点）
- **版本号必须先于 commit 改好**：commit 前先 bump VERSION 文件并一起暂存，不要提交完再补版本号。
- **commit message 用 Conventional Commits 英文风格**（如 `feat: add git_ops tool integration`、`fix: correct boot animation version display`），与项目现有英文 commit 一致。破坏性变更在类型后加 `!`（如 `feat!: ...`）。
- **不要提交敏感文件**：`.env`、`*.key`、`*.pem`、`config.json`（含密钥时）、`token*`。提交前用 status 逐项确认。
- **不要提交临时产物**：`*.SLDPRT` 测试件、`__pycache__/`、`*.pyc`、`file_checkpoints/`（会话快照）、截图/日志临时文件，不要提交tmp、history文件夹下的东西。
- **显式传 path**：Octopus 是多进程框架，UI 与 Agent 进程 cwd 可能不同，git_ops 调用一律显式传项目根绝对路径，避免误操作到错误仓库。
- **push 前先 pull**：`--ff-only` 拉取，若分叉失败不要自动 merge，回报用户让用户决定。
- **危险操作需确认**：force push、`checkout` 丢弃未提交改动、删除分支等，执行前先用 `ask_user_question` 问用户。
- **commit 粒度**：一次提交聚焦一个逻辑改动；版本号 bump 与功能改动可同一次提交（message 带版本号如 `feat: add X (v0.7.0)`），也可单独提交 `chore: bump version to 0.7.0`。
- **提交前先确认**：push前必须调用ask_user_question工具和用户确认后才能提交。

## 详细参考
- 版本号规则、bump 判定、commit message 规范：[versioning.md](Skill/CodeCommit/versioning.md)