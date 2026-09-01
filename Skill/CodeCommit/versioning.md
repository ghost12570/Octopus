# 版本号规则与 Commit Message 规范

## VERSION 文件
- 位置：项目根目录 `VERSION`，纯文本一行，内容为语义化版本号，如 `0.7.0`。
- 格式：`MAJOR.MINOR.PATCH`，三段非负整数，无前缀（不要写 `v0.7.0`，`v` 前缀只在 git tag 用）。
- 读取：`Common/version.py` 的 `get_version()` 读取此文件，UI 启动时显示在 logo 下方欢迎行（`Octopus  v0.7.0  ·  Welcome back!`）。
- 读取失败时 `get_version()` 兜底返回 `0.0.0`，不抛异常。

## 语义化版本（SemVer）bump 规则
| 改动类型 | bump 哪段 | 示例 |
|----------|-----------|------|
| 修 bug、小调整、不改接口 | PATCH +1 | 0.7.0 -> 0.7.1 |
| 新增功能/工具/Skill，向后兼容 | MINOR +1，PATCH 归 0 | 0.7.0 -> 0.8.0 |
| 破坏性变更（删接口/改签名/不兼容重构） | MAJOR +1，MINOR/PATCH 归 0 | 0.7.0 -> 1.0.0 |

判定依据看本次 commit 的类型：
- `fix:` -> PATCH
- `feat:` -> MINOR
- `feat!:` 或 message 含 BREAKING CHANGE -> MAJOR
- `chore:`/`docs:`/`refactor:`（无行为变化）-> 通常不 bump；若单独发版则 PATCH

## bump 操作步骤
1. `read_file(path="VERSION")` 读当前版本（如 `0.7.0`）。
2. 按本次改动类型算出新版本（如 `0.8.0`）。
3. `edit_file(path="VERSION", mode="replace", old_str="0.7.0", new_str="0.8.0")`。old_str 用完整旧版本号确保唯一匹配。
4. 把 VERSION 加入本次 `git_ops(action="add", path=..., files=["VERSION", ...])`。

## Commit Message 规范
采用 Conventional Commits（英文），与项目现有 commit 风格一致：

```
<type>: <简短描述>

<可选正文，说明动机/影响>
```

常用 type：
- `feat` 新功能/新工具/新 Skill
- `fix` 修 bug
- `refactor` 重构（不改行为）
- `docs` 文档
- `chore` 构建/配置/版本号等杂项
- `test` 测试

规则：
- 描述用英文祈使句小写开头（`add git_ops tool` 而非 `Added git_ops tool`）。
- 标题不超 72 字符；细节放正文。
- 破坏性变更：标题类型后加 `!`（`feat!: drop old API`），或正文写 `BREAKING CHANGE: ...`。
- 一次提交聚焦一个逻辑改动，不要把无关改动混在一起。

## 版本号与 commit 的关联
- 方式 A（推荐）：VERSION bump 随功能改动同一次提交，message 标题带版本号标记，如 `feat: add git_ops tool integration (v0.8.0)`。
- 方式 B：功能改动先提交，再单独提交 `chore: bump version to 0.8.0`。适合大改动分多次提交后统一发版。
- 不要：提交功能改动却不 bump 版本号（会导致 UI 显示版本落后于实际代码）。