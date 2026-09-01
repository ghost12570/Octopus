# TimeSync 开发记忆卡片

> 用于跨会话沉淀关键信息，下次开发前**先读这份**再动手。

## 使用守则（给未来的 Cursor 会话看）

1. **开会话时先读这份**，避免重复踩坑 / 重复讨论已定论的设计。
2. **结束会话前必须更新这份**——每次用户说"收尾 / 提交 / 下次继续"或对话自然结束时，主动把本轮会话里出现的**新事实、新坑、新决策、待办进展**追加到对应章节，并更新顶部"最近更新"日期。不需要用户明确要求，当作默认动作。
3. 追加内容遵循"事实优于过程"：记录**结论**（"AEEE variant 是 Zeekr_CC1E"）而不是对话过程（"用户又问了一遍 variant 怎么配"）。
4. 过时信息（已失效的假设、被推翻的方案）要么删除，要么移入 §8"历史踩过的坑"并标注"已失效"，不要留在主章节误导。
5. **`git commit` 和 `git push` 都必须由用户显式发起，禁止自动 / 主动询问**。
   - ✅ 允许自主：编辑文件、`git add`（暂存）、新建 branch、本地 merge / rebase、smoke test / 跑脚本（**任何不写历史的动作**）
   - ❌ 禁止自主：`git commit` / `git commit --amend` / `git push` / `git push --force` / 创建远程分支 / 开 PR / 删除远程分支 / 任何写本地或远程历史的动作
   - **不要在每次小改动后追问"要 commit 吗 / 要 push 吗"**。改完代码就停下，安静等用户指令。
   - 用户明确说"提交 / 上传 / commit / push / 推上去 / 同步到 origin / 开 PR"才是指令。模糊措辞默认按"先不做"处理。
   - 即使本轮对话前面已 commit 或 push 过，**每次新的写历史动作都要等新指令**，不能基于上一次推断这一次也行。
   - 例外：用户说"准备 / 整理 / staged 一下" → 可以 `git add`，但**不**触发 commit。
6. **`.cursor/` 下任何文件都属于本地配置，不上传**。`.gitignore` 第 13 行已配置 `.cursor/` 整体忽略；将来若有人想把 `.cursor/rules/*.mdc` 通过 negation 例外提交，**必须先问用户**。Cursor rule、hook、workspace 设置、attempts 历史等都是 per-machine 个人偏好，不应污染 team repo。
7. **改 `skills/<本 skill>/` 之外的文件需要先和用户商量（用户授权 2026-05-09）**：早期约束是"不要改 skills 之外的文件"，已升级为"**可以改任何文件，但 `skills/<active skill>/` 之外的改动必须先和用户商量、且不能对其他 skill 产生负面影响**"。
   - **商量的形式**：用 `AskQuestion` 给出 2~4 个明确选项 + 简短的 trade-off 说明，等用户回 `go_ahead` / 选项 ID / 自然语言确认后再动手。**不要**先动手再事后通知。
   - **"不能负面影响其他 skill" 的硬要求**：跨界改动（agent/、web/、config/ 等共享代码）必须**带 smoke 验证至少一条 regression 用例**，证明非本 skill 的现有路径行为不变。例如 #23 改 `agent/tool_output.py::from_legacy` 时 smoke 第 4 场景就是"envelope 无 selector flag → 不污染 to_dict 普通路径"的 regression 守卫。如果暂时想不到 regression 场景，至少跑一遍 `pytest tests/` 看有没有红色。
   - **典型合规跨界**（参考 #23 案例）：framework 端真正的 bug 影响所有 skill，skills/ 内无路可走（hook 自动加载机制实际不存在等），且改动是"对齐两条已存在的处理路径行为"这种风险极低的修复 → AskQuestion → 用户授权 → 改 + smoke → 写 NOTES。
   - **典型违规**（不要做）：改 `agent/llm_config.py` 的 default profile、改 `config/projects.json`（它是用户私人项目注册表）、删 `tests/` 下别的 skill 的用例、改 `web/static/js/components/ChatPanel.js` 的非本 skill UI 路径——都需要事先商量。
   - **`config/.env.local`**：是用户机器的本地秘密，**永远不主动改**，但**可以读**来诊断 LLM 连通性问题（参考 #17）。

最近更新：2026-05-14（#33 extract 多文档并行 + SARA framework subprocess timeout 兜底：#32 改完用户重跑发现新问题"气泡又没了"。诊断 SARA 后端 log 真相：第一次 17:01 `工具执行超时（300s）`——是 SARA framework subprocess timeout 杀的，**不是脚本卡死**；第二次 17:55 envelope 正常 emit 但前端没渲染气泡——SSE event 实际到达，但 history recovery 拉出 progress_reporter 的 AIMessage 把用户带偏了。修法：① cantsyn/stbm `for f in input_files` 改 ThreadPoolExecutor 多文档并行（总时长 4-5min → ~2min，进 SARA 300s 安全区）；② SKILL.md 加最高优先级硬规则 LLM 调 timesync_extract.py 时 timeout=900s；③ _llm_client 同时传 `timeout=` 和 `request_timeout=` 双保险 + 默认 90s（60s 实测 borderline）。气泡渲染问题暂未根治，待用户开 dev-tools 抓 SSE event 才能诊断。详见 §8 #33）

---

## 1. 架构速记

TimeSync 是**三阶段**工作流，**不是**一条龙脚本：

| 阶段 | 脚本 | 输入 | 输出 |
|---|---|---|---|
| extract | `timesync_extract.py` | 需求文档(PDF/Word/...) | 参数 Excel |
| apply | `timesync_apply.py` | Excel + 原 ARXML | `_new.arxml`（变更列表见 stdout JSON 的 `details`，不再写 sidecar Excel） |
| codegen | `timesync_codegen.py` | `_new.arxml` + PVER + variant | AEEE Pro 生成的 C/H |

脚本目录：`skills/cubas_timesync_workflow/scripts/`
Skill 目录：`skills/cubas_timesync_workflow/`（仅此一个；曾尝试 `skills/TimeSync/` 分组目录但已回退为 flat 布局，因为 reviewer 倾向最小化框架改动）
记忆目录：`skills/cubas_timesync_workflow/memory/`（本文件所在）
文档目录：`skills/cubas_timesync_workflow/docs/`（CHANGELOG 等）
启动器：`skills/cubas_timesync_workflow/Debug/start.bat`（双击启动 SARA 全栈：python -m web + 自动开浏览器到 :8080；脚本退 3 级到仓库根再 run）

**触发词消歧义（重要，SKILL.md §"触发词到动作的映射"）**：

- "生成 StbM/CanTSyn ARXML" / "应用参数" / "apply" → **纯 apply**，不碰 PDF
- "**一键**生成 ARXML" / "从需求生成 ARXML" / "提取并应用" → extract + apply 合并
- "生成代码" / "codegen" → codegen，前提是 `_new.arxml` 已存在

---

## 2. 设计原则：约定下沉到脚本

**血的教训**：依赖 LLM 严格遵守 SKILL.md 的写法**不可靠**。LLM 会：

- 幻想不存在的 flag（`--list-params` / `--auto` / `--detect`）
- 把 active project 的 `model` 字段（`CC1E`）当 `--variant` 塞进去
- 在明明让它做 apply 的情况下跑去问 PDF 页码

**对策**：把"约定"写进脚本本身，不依赖 LLM 做对的事。

- `timesync_apply.py`：零参数调用（只需 `--module`）。`--params` / `--arxml` 不传时通过 skill-local helper `_project_paths.py` 发现：先看 `$SARA_PROJECT_{INPUT,OUTPUT}_DIR` env vars，没有就**从脚本所在位置向上 walk 找 `config/projects.json`** 并读 `active_project_id`→`projects[].path`。这条路径让 skill 不依赖 SARA 框架注入 env var，可独立 copy-paste 进 Cursor/Claude workspace。
- `timesync_codegen.py`：零参数调用（只需 `--module`）。`--arxml` / `--modified` 自动按 `<Module>_EcucValues.arxml` 推导；PVER + variant 从 `.sara_timesync_config.json` 读；`_new.arxml` 不存在时返回 `needs_apply`。
- `timesync_codegen.py --module both` (或等价 `stbm,cantsyn`)：在**一次 tool call** 内串行跑 StbM + CanTSyn 子进程，末尾打聚合 FINAL STATUS。用来解决"LLM 答应分两步但忘了发第二个 tool call"的问题。**范围仅限 TimeSync 两个子模块，不会动 AEEE 里其它 BSW 模块**。历史别名 `all` 有歧义（像是"所有 BSW 模块"），保留兼容但不推荐。
- 发现失败时返回 `success=true` + `needs_*` + `[ACTION REQUIRED] <message>`，不硬报错；LLM 读到 `[ACTION REQUIRED]` 就把 message 转给用户。
- 返回 JSON 里带 `summary_line` 人类可读一句话，SKILL.md 要求 LLM 原文引用，堵住幻想空间（例：`changes=0` 时 apply 会说"ARXML 已与 Excel 一致，无需再改"，防止 LLM 乱编"没找到 Excel"）。

**未来新增脚本也应照此模式**：默认参数从 env var / 缓存推断，缺失时给 LLM 一个"可转述的人类消息"而不是 argparse 报错。

---

## 3. AEEE Pro / CUBAS 硬性知识点

- **`-p` 必须是 AEEE workspace 目录**（例：`<repo>/config/cubas/AEEE_mic_J6e`），**不是**仓库根。
  - `timesync_codegen.py` 的 `_normalise_pver` 会自动向下找，但用户显式传路径时也必须遵守。
- **`-m` 必须是 `variants.mic` 里 `[conf:<name>]` 段的真实 key**（例：`Zeekr_CC1E`），**不是** SARA 项目的车型简称（`CC1E`）。
  - 用 `timesync_list_variants.py` 解析 `variants.mic` 拿真实候选，**禁止**猜。
- **`-r` 是性能关键**：带 recipes 约 30s；不加是完整 rebuild 约 13 分钟（26× 慢）且容易因无关模块报错失败。
- **recipes 命名不统一！** 每个 BSW 模块的 action ID 由其 `<PVER>/cubas/.../<Module>/*_BAMF.arxml` 的 `<SHORT-NAME>` 决定：
  - StbM（oAW 模板）→ `StbM_Validate,StbM_Generate`
  - CanTSyn（Java 类）→ **`CanTSynValidator,CanTSynGenerator`**（无下划线！写 `CanTSyn_Validate` 会被拒绝为 `No Action or Cluster with id ... found!`）
  - `_guess_recipes` 按此表硬编码了 StbM + CanTSyn 的真名；新模块或其他 PVER 若命名不同，用 `--recipes` 覆盖，或更新该表。
- 已在 ZEEKR CC1E PVER 验证成功的命令模板：
  ```
  bsw_codegen.cmd -cdgb rebuild -p <PVER> -m Zeekr_CC1E -r StbM_Validate,StbM_Generate
  bsw_codegen.cmd -cdgb rebuild -p <PVER> -m Zeekr_CC1E -r CanTSynValidator,CanTSynGenerator
  ```

---

## 4. 已知 SARA 框架行为

- **SKILL.md 有内存缓存**：agent 侧会把每个 skill 的 SKILL body 缓存在内存里，SKILL.md 改动后**必须重启 web 服务**（`start.bat` 重跑）才对 LLM 生效。
- **env var 注入（已失效，2026-04-24 上游 refactor 移除）**：早期 `agent/subprocess_tool.py` 会注入 `SARA_PROJECT_{INPUT,OUTPUT}_DIR`，但当前 main 已无此逻辑。skill 必须靠自己的 `_project_paths.py` walk-up 解析 `config/projects.json`。env vars 仍被尊重（如果别处显式设置）。
- **output 镜像（已变契约，2026-04-24 上游 stdout envelope refactor）**：旧 contract 是脚本在 stdout 末尾打印 JSON `{output_files: [...]}`，框架按此镜像。**新 contract** 改成扫 `<script_dir>/output/` 目录下所有文件。timesync 脚本目前写到项目 Output 而非 skill 内部 output 目录，所以**不依赖**框架镜像；如果将来需要镜像，要么改写到 `<script_dir>/output/`，要么用 `___SARA_RESULT_V1___<json>` 信封（见 `agent/subprocess_tool.py::extract_envelope`）。
- **Windows 编码**：Python 默认 stdout 是 cp1252，中文 `[ACTION REQUIRED] 找不到…` 会 UnicodeEncodeError。所有 skill 脚本 `main()` 开头必须加：
  ```python
  for stream in (sys.stdout, sys.stderr):
      try:
          stream.reconfigure(encoding="utf-8", errors="replace")
      except Exception:
          pass
  ```

---

## 5. 成功/失败判定契约

`timesync_codegen.py` 的 stdout 末尾**必须**有一段：

```
===== FINAL STATUS =====
✓ <Module> codegen SUCCESS — N files under <path> ...
========================
```
或
```
===== FINAL STATUS =====
✗ <Module> codegen FAILED — exit code <N> ...
========================
```

LLM **只认这段**，不得根据中间进度日志（`XX_Validate :: Success` 之类）判断整体成败。这是 SKILL.md 硬约束。

`timesync_apply.py` 的契约是 stdout 末尾 JSON 里的 `success` 字段（单行 JSON）。

---

## 6. 当前测试项目（手头机器）

`config/projects.json` 当前的 active 在变（BAIC V41 / ZEEKR CC1E 切换过）。两个项目都验证过：

| Project | Path | 备注 |
|---|---|---|
| ZEEKR CC1E (HorizonJ6/ETAS) | `workspace/HorizonJ6/ZEEKR/CC1E/ETAS` | StbM + CanTSyn 全 pipeline 跑通；AEEE PVER 路径 `C:\pj-middletrim_xccn_rpu\zeekr_apl\config\cubas\AEEE_mic_J6e`；真实 variant `Zeekr_CC1E` |
| BAIC V41 (HorizonJ6/ETAS) | `workspace/HorizonJ6/BAIC/V41/ETAS` | apply 零参数路径下能正确 walk-up 到 active project Output |

**注意 lru_cache 陷阱**：`_project_paths.py::active_project_root` 用了 `@lru_cache(maxsize=1)`，意味着进程**整个生命周期**只读一次 `projects.json`。每次脚本通过 `run_skill_script` 跑都是新子进程，所以正常使用没事。但如果未来把 helper 直接 import 进 long-running 进程（如 web server），切换 active project 后**必须重启 web** 才会重新读，否则它一直认上次的 project。

---

## 7. 待办 / 下次开发入口

- [ ] （可选）`timesync_pipeline.py` 包装脚本：一条指令 extract → apply → codegen，适合"需求到代码"一键化
- [ ] （可选）`timesync_codegen.py` 的 `<project>/.sara_timesync_config.json` 改到 `skills/cubas_timesync_workflow/memory/<project_id>.json`，集中 skill 级记忆
- [x] ~~StbM 提取 0 变更的根因~~：已证实是"Excel 9 个参数值与 ARXML 当前值完全一致" — 这是正常行为，apply 在 changes=0 时**故意不写** `_changes.xlsx`，summary_line 已加文案明确告知（防 LLM 幻想"找不到 Excel"）。
- [x] ~~web 服务重启验证~~：已通过 PR #3 merge 进 main。
- [ ] （周边）上游 GHES CI 一直 red，根因是 `runs-on: ubuntu-latest` 但实例没注册该 label 的 runner，所有 job 等 3 天后 cancel。**不是 SARA 代码问题**，但要让 owner 知晓；可建议改 `runs-on:` 到现存 self-hosted label。

---

## 8. 历史踩过的坑（防复发）

1. **`agent/config.py` 删除引发 `run_skill_script` 缺失** → 所有 skill 崩溃。教训：上游 refactor 后必须跑 `tests/test_tools_extended.py`。
2. **apply 产物 `_new_changes.xlsx` 没被镜像** → 因为脚本只报 `output_file` 单数。修复：必须用 `output_files` 列表。
3. **LLM 把 `CC1E` 当 variant** → AEEE Pro 报 "Cannot set the variant CC1E"。
4. **没加 `-r recipes` 跑 codegen** → 13 分钟超时 + 无关模块报错。
5. **SKILL.md 改了但没重启 web** → LLM 行为不变，以为改动没生效。
6. **Windows 中文 stdout cp1252 编码错误** → 见 §4。
7. **LLM 承诺"分两步"但忘了发第二步 tool call** → 本地模型在多轮计划里容易掉事。对策：脚本支持"单 tool call 内串行跑多模块"（见 codegen `--module both`），别依赖 LLM 自己串联。
8. **CanTSyn recipes 踩坑**：最初按 StbM 命名类推写了 `CanTSyn_Validate,CanTSyn_Generate` → AEEE Pro 报 `No Action or Cluster with id 'CanTSyn_Validate' found!`。真正的 action 名来自 `CanTSyn_BAMF.arxml` 的 `<SHORT-NAME>`，是 Java 类名 `CanTSynValidator,CanTSynGenerator`。教训：**recipes 命名必须查 BAMF 文件**，不能按套路猜。
9. **Chat 耗时计时器乱跳**：`ChatPanel.js` 里 interval 用 `querySelectorAll(".chat-timer")` 更新**所有** timer 节点，两次 Send 并存时两个 interval 互相覆盖 → 数字秒级跳变。修复：每个 thinking 气泡的 timer span 分配 unique id（`chat-timer-<ts>-<rand>`），interval 只 `getElementById` 定位**自己这一个**。教训：前端多实例 DOM 操作禁用 querySelectorAll 批处理，必须 id 隔离。**注：此修复在最严版 PR 中被砍**（限定 skills/ scope），如需重做需另开 PR。
10. **PR scope 演变**：本次 TimeSync 工作初始 PR #3 是 `skill grouping + project adoption + chat-timer-fix + vendor + timesync` (~60 文件 / 4 commit)。Reviewer 倾向最小化框架改动 → 收敛过两次：先去掉 `agent/skills.py` 双层扫描（回退分组目录）→ 再砍 `agent/subprocess_tool.py` env-var 注入和所有 web/UI 改动 → 最终单 commit 20 文件**纯 skills/ 改动**。教训：开 PR 前先和 reviewer 对齐 scope，避免反复 force-push 改写历史。
11. **Fork-based PR 工作流踩点**：用户对 origin 仓库默认无 push 权限，必须 push 到自己的 fork（`myfork`），从 fork 开 PR 到上游。GHES API `POST /repos/{owner}/{repo}/pulls` 创建跨 fork PR 时，`head` 字段用 `<fork-owner>:<branch>` 形式（如 `HYG2SZH:feat/timesync-workflow-v2`）。后来 owner 给了直接 push origin/main 的权限，省去 PR 流程。
12. **PowerShell UTF-8 陷阱**：写带中文的 commit body / PR body 时，`Get-Content -Raw -Encoding UTF8` 在 PS 5.1 上**仍会写入 BOM** 给 git/HTTP layer，导致 GHES API 422 "Invalid request"。正确写法是 `[System.IO.File]::ReadAllText($path, [System.Text.Encoding]::UTF8)` + 用 `New-Object System.Text.UTF8Encoding $false` 显式无 BOM 写文件。所有 commit message 临时文件用这套办法，否则 `git log --format=%B` 看到的字符会带 `﻿` 前缀。
13. **`git push origin main` 403**：上游说"已加 collaborator"但 push 还 403，原因可能是：(a) 邀请未 accept（去 `<host>/account/invitations` 接受）；(b) collaborator 角色权限不够（要 Write 或 Maintain，Read/Triage 不行）；(c) branch protection（用 `GET /repos/{r}/branches/main` 看 `protected` 字段）。GHES 上 collaborator API 拿不到（403）就说明根本不在列表里，要 owner 重新 settings/access 加并让你 accept。
14. **GHES CI 长期 red ≠ 代码问题**：所有 job 4 个全 fail，log 全是 `Waiting for a runner to pick up this job... Job is completed before starting.`，时间戳显示 3 天后被 auto-cancel。根因是 `runs-on: ubuntu-latest` 但 GHES 实例**没注册** ubuntu-latest 标签的 runner（ubuntu-latest 是 GitHub.com 公有 runner，企业版需要自建 self-hosted）。所有人 commit 都长期 red，不是你引入的，main 也无 branch protection 不阻止 push。
15. **CanTSyn extract Excel 多 sheet 重构（2026-05-08）**：用户反馈"按 general / domain 容器区分 + AUTOSAR 层级 + 不要平铺"。最终布局：`Overview → 1_General → 2_<dom1> → 3_<dom2> → ... → Parameters → Requirements → Validation`。**关键约束**：原 `Parameters` sheet（平铺 8 列 `TimeDomain/Container/Parameter/Value/Source/ARXML 现有值/Diff/Apply`）必须**原封不动保留**，因为 `cantsyn_arxml_writer.load_params_from_excel` 默认 `sheet_name="Parameters"`，**改名/改列就立刻把 apply 阶段打破**。新加的 sheet 是"只读视图"，给人看；写程序读参数永远走 Parameters sheet。Sheet 名不能含 `[]:*?/\` 且 ≤ 31 字符（`_sanitize_sheet_name`）。
    - **首版尝试（已废弃）**：把 Master / MasterPdu / Slave / SlavePdu / 4 个 DataIDList 当成 sibling 平级排序 → 用户对照 AEEE Pro tree view 截图指出**MasterPdu 实际嵌套在 Master 内部、DataIDListElement 嵌套在 List 内部**。
    - **修正版（当前）**：加 `_PARENT_OF` 子→父映射表 + `_build_domain_tree` 把 flat rows 重组成嵌套 dict（`domain_params` / `children` / 递归 `children`），渲染时用 `_emit_subgroup` 递归走 + xlsxwriter 的 `outline_settings(symbols_below=False)` 让 [+]/[-] 折叠按钮显示在 header 上方（跟 AEEE 体验一致）。Container 列文本按 depth 加 2/4 空格缩进。
    - **StbM 同步重构（2026-05-08 后续）**：用户给了 StbM 的 AEEE Pro tree 截图，要求同样布局。在 `stbm_llm_extractor.py` 复制了一份 cantsyn 的 helper 体系（独立维护，不抽 shared module —— schema 的 hierarchy/parent map 差异够大，DRY 反而麻烦）。StbM 树只有 2 层（TimeBase + 内部 LocalTimeClock/TimeCorrection/TimeRecording/NotificationCustomer/Validation/Thresholds/FallbackTimeClock），但用同一个 `_emit_subgroup` 递归 helper，将来要加更深嵌套不用改主体。Sheet 命名前缀 `1_General / 2_<TB1> / 3_<TB2> / Parameters / Requirements / Validation`。Container 列名差异：StbM 用 `TimeBase`，CanTSyn 用 `TimeDomain` —— 两边各自独立处理，互不影响。
    - **`_consume_coord` fallback 误吞 baseline 行 bug（2026-05-08 同日补丁）**：用户实跑 StbM extract，发现 PMT sheet 缺了 `StbMSynchronizedTimeBaseIdentifier` —— 真实 ARXML 里 PMT/RTC 都有这个参数。根因：LLM 把 PDF 里的提取结果以 `TimeBase='default'` 通用名输出，`_baseline_lookup` 走 fallback "扫遍所有 TB 找匹配" 凑出 baseline 值（用于 diff 显示），但 `_consume_coord` 把扫到的第一个真实 TB（PMT）的 (container, param) 标 consumed → pass-2 baseline backfill 跳过 PMT.Identifier → PMT sheet 永远丢这一行。修法：`_consume_coord` 只在**精确 tb 名匹配**时 consume，fallback 模式只查不消耗。StbM 和 CanTSyn 同时改，因为是共有 bug。教训：tolerant lookup 的"副作用"必须严格隔离 —— 数据展示可以"借"，但状态记账（consumed set）必须按真实 coordinate。
16. **LLM 幻想 extract flag 名 + 漏传 --module + 误读 success=true**：本地 Qwen3 看到 SKILL.md description 里 "requirement documents" 字样后，调脚本时把 `--input` 写成 `--requirement`，把 `--output-dir` 写成 `--output`，并且**完全省略 `--module`**。
    - **flag 别名归一**：`timesync_extract.py::_normalise_argv` 把已知幻想 flag（`--requirement` / `--doc` / `--document` / `--file` / `--pdf` / `--output` / `--out` / `--page` / `--mod` / `--type` 等）静默 rename 成真名。
    - **--module / --input 缺失走 needs_***：参考 codegen 的 needs_pver / needs_variant。`--module` 缺失时先从 input 文件名里 grep `stbm` / `cantsyn` 推断；推断不出走 `_emit_needs("needs_module", ...)`；`--input` 缺失同理走 `needs_input`。
    - **`success=false` 而非 `success=true`**：codegen/apply 的 needs_* 用 `success=true`，但**本地 LLM 看到 `success=true` + `[ACTION REQUIRED]` 会误判为"成功了"**（UI 渲染绿色 √，LLM 不转述消息）。改成 `success=false` + `error` 字段 + `sys.exit(1)`，让框架渲染红色失败卡片，LLM 强制看到失败状态后才会转述 ACTION REQUIRED 消息给用户。
    - 教训：**`success=true + needs_*` 模式对其它 skill 可能仍 work，但 extract 这种用户高频触发、中间状态多的场景必须 `success=false`**。LLM 多轮对话里"已经在 plan 里写'我会补 --module'但实际 tool_call 时仍漏传"的问题靠脚本兜底解决，不靠 SKILL.md 约束（SKILL body 还有内存缓存延迟生效问题）。

17. **LLM API 配置链条 + MSP 网关连通性（2026-05-08）**：本机 SARA 后端的 LLM 配置坑了一整轮：
    - **`.env.local` 优先级最高，热改不生效**：`agent/llm_config.py::resolve_settings` 优先级是 explicit args > `.env.local` > YAML profile > env vars。`.env.local` 是进程启动一次性加载的，热改要重启 SARA。
    - **`LLM_BASE_URL` 必须只到 `/v1`**（OpenAI-SDK 兼容协议）：写成 `http://localhost:11434/v1/chat/completions` 会被 SDK 再拼一次 → 双 `/chat/completions` → Ollama 返回 `404 page not found`。`langchain_openai.ChatOpenAI` 自己拼 path。
    - **`LLM_CONFIG=<profile>` 必须真实存在**：写不存在的 profile 名（如 `bosch_msp`）时 `_get_config_profile` 返回空 dict，**不会**回退到 `default`，需要写 `LLM_CONFIG=default` 或注释掉这行。
    - **MSP 网关 `https://app01-co0611-msp-cn.app.bosch.com/v1` + `Qwen/Qwen3.5-27B`**：参考 LiLA 的 `bosch_internal` profile，本机直连可达（不用代理、不需要 VPN），且 `api_key="test-key"` 占位即可。完整 ready-to-use `.env.local` 模板：
      ```
      LLM_CONFIG=default
      LLM_API_KEY=test-key
      LLM_BASE_URL=https://app01-co0611-msp-cn.app.bosch.com/v1
      LLM_MODEL=Qwen/Qwen3.5-27B
      LLM_TEMP=0.3
      LLM_SSL_VERIFY=false
      LLM_USE_SYSTEM_PROXY=false
      ```
    - **PowerShell `Invoke-WebRequest` 探测假阴性**：PS 5.1 .NET HttpWebRequest 在 Bosch 自签证书链上 TLS 握手会挂死 4+ 分钟无响应，但 Python httpx 直连 0.45 秒返回 200。**诊断 SARA 是否真能连 LLM 必须用 Python httpx**（参考 LiLA/SARA 实际跑的代码路径），不能信 `Test-NetConnection` 或 `Invoke-WebRequest`。
    - **YAML default profile 的 `10.161.151.72:11434`** 是 Bosch 内网 Ollama，需要在公司内网/VPN 才能访问；不在内网就走 MSP 网关。

18. **`config/projects.json` 注册 ≠ workspace 创建（2026-05-08）**：在 `projects.json` 里写一条 `"id": "...", "path": "workspace/HorizonJ6/ZEEKR/CC1E/ETAS"` 项目记录后，框架（`agent/prompts.py::_build_project_context`）会在 system prompt 里报"Input 目录尚不存在"——目录是不是真存在框架不会自动创建，**得用户手工 mkdir 并放入 PDF/ARXML**。教训：从 `projects.json` 加新项目后，第一件事是 `mkdir <path>/Input <path>/Output`，再把真实输入文件放进去。

19. **LLM "美化" 文件名 + 磁盘路径 hallucination（2026-05-08）**：本地 Qwen3.5-27B 在调脚本时把真实文件名 `zeekr_Base-Tech-SWRS-ADCU6-V011.pdf`（连字符无空格、`V011`）"美化"成 `zeekr_Base Tech SWRS-ADCU6-V01 1.pdf`（空格分隔、`V01 1`），脚本 `FileNotFoundError`。LLM 在解释错误时甚至**进一步编造**磁盘路径 `D:\AI\SARA\workspace\...`（实际是 `C:\Users\HYG2SZH\Desktop\SARA\SARA\workspace\...`）。
    - **症状**：tool_call 失败、错误信息里出现项目根本不存在的磁盘根、文件名跟实际差几个空格/连字符。
    - **核实方式**：用 `cmd /c 'dir /b <project Input>'` 直接列实际文件名，对比 LLM 调用参数的字面值。
    - **预防**：SKILL.md 里可以加一句"调脚本时必须用 system prompt Input 清单的文件名**原文**复制粘贴，禁止改写空格/连字符/版本号"。但本地 LLM 偶尔仍会失忆，**最终兜底是 #20 的"省略 --input 让脚本驱动 FileSelector 气泡"** —— 用户在 UI 直接勾选，文件名由前端拼，LLM 无机会改写。
    - **副作用**：之前一条对话里 LLM 报 `FileNotFoundError` 后**又编造**"已成功生成 Excel"消息（hallucinate tool_result），用户以为成功，实际硬盘上没文件。验证产物时不能只看 LLM 文字，必须 `dir /b <Output>` 自查。

20. **多文件需求输入 + FileSelector 气泡触发（2026-05-09）**：让 `timesync_extract.py` 在 `--input` 缺失时不再硬走 `needs_input`，而是扫 `<project>/Input/` 下支持的扩展名（`.pdf .docx .doc .eml .msg .txt .md`）后按候选数三分流：0 → `needs_input`；1 → 直接用唯一候选（向后兼容、省一轮交互）；≥2 → `needs_selection + available_files`，触发前端**已存在**的 `FileSelector` 多选气泡（`web/static/js/components/ChatPanel.js` 103-224 行 + tool_result handler 666-677 行）。
    - **关键契约：`needs_selection` 必须 `success=true` + exit 0**：跟 `needs_input/module/...` 用 `success=false` 不一样。SARA 框架 ChatPanel.js 在 `evt === "tool_result" && data.result.needs_selection && data.result.available_files` 路径下渲染气泡 —— 只有走 `tool_result` 这条事件流（即工具"成功"返回）才会进入这个分支；若用 `success=false`，框架走 fail handler，气泡永远不显示。新增 `_emit_needs_selection(available_files, message)` helper 专门负责这种情况。代价：LLM 可能误判"成功了"——但 LLM 看到 `summary_line` 里 `[ACTION REQUIRED] ... (N 个候选文件)` 和 stdout 显式提示"do nothing; new user message arrives after they submit"，正常会保持沉默等用户提交。
    - **多文件 extract 实现**：`extract_params_from_file` 重构成 wrapper，新公共 API `extract_params_from_files(input_files: list, ..., merge_strategy="last_wins")` 调用 `_extract_pipeline(file)` per file → list of dicts → `_merge_results` 合并（last-wins，沿用现有 chunk-merge `dict.update` 语义，零行为变更）→ `_persist_excel` 写一次 Excel（StbM 和 CanTSyn 各一份对称实现）。`_validation_warnings` 跨文件 union 累加。`requirements` 不去重（同 REQ-ID 在不同文档可能有不同表述都保留）。
    - **`--input` 多文件语法**：逗号分隔 `"a.pdf[1-50],b.docx,c.eml"`，**跟前端 FileSelector `onConfirm` 拼接的字符串格式一致**，前后端零适配层。`--pages` 多文件时只对未嵌入 `[range]` 的 PDF 生效，非 PDF 静默跳过。
    - **生效条件**：用户场景里 SARA 后端要重启（`.env.local` / 脚本代码热改不生效，参考 #4 第 1 条）。重启后 LLM 收到 system prompt 仍会列出 Input/ 文件 —— 但 SKILL.md §1 明确告诉它"**省略 --input** 让脚本扫"，所以即使 LLM 看到清单也别自己挑。这是 NOTES.md §2 "约定下沉到脚本" 原则的又一次应用：把"该不该弹气泡"的判断从 LLM 移到脚本本地。
    - **2026-05-09 v2 修订**（→ 见 #21）：`len==1` 直接用分支被砍掉，候选 ≥1 都走气泡。

21. **统一气泡决策：取消"LLM 自动挑文件 + 反问页码"（2026-05-09）**：#20 留的"1 候选直接用"分支在实战里**反而帮倒忙**——本地 Qwen3.5-27B 看到 system prompt 给的 Input 清单后**根本不调脚本**，自己 reasoning："PDF 是需求文档 → 直接挑 → 触发 SKILL.md §2 的'PDF 必须先反问页码'硬规则 → 反问页码"。结果：① ARXML 和 docx 被 LLM 自己在 reasoning 里过滤掉（截图里 Input 实际有 PDF + 中文 docx，LLM 只提"1 个 PDF"）；② 用户在对话里被打字回页码而不是用 UI 的页码输入框；③ FileSelector 气泡永远不弹。
    - **修复**：彻底去掉"len==1 fast-path"，`timesync_extract.py::main()` 现在 0 候选 → `needs_input`，**≥1 都走 `needs_selection`**，让前端 `FileSelector` 两步气泡（step=select → step=pages）做唯一权威 UI。
    - **SKILL.md §1+§2 同步改写**：§1 加"【最高优先级 / 不可绕过】无论几份候选第一步都省 `--input` 调脚本"；§2 整段改成"页码已下沉到气泡 step=pages，LLM **不要在对话里反问页码**"；§3 `--pages` 标注"几乎用不到，气泡会把页码以 `file.pdf[1-50]` 嵌入 `--input`"。三处一起改才能彻底打掉 LLM 的"自己挑文件 + 反问页码"两步快捷反应。
    - **前端原生支持，零改动**：`ChatPanel.js::FileSelector` (103-224 行) 已经是两步：`step=select` 复选框选文件 → `handleFileConfirm` 检测 `selected` 里有 PDF 才进 `step=pages` → 每个 PDF 渲染独立 `<input placeholder="页码范围，如 1-50 或 10-30,45-80（留空=全部）">`（line 155-162，仅 PDF 显示，docx/email 自动跳过）→ `handleFinalConfirm` 拼成 `[{path, pages}, ...]`。提交后由调用层拼 `--input "a.pdf[1-50],b.docx"`，跟脚本 multi-file 语法天然对齐。
    - **教训**：跟 LLM 抢"判断时机"是死路，把 LLM 的判断权全部下沉到脚本（"什么时候弹气泡 / 怎么收页码"全脚本说了算），LLM 只剩"调脚本 + 转述消息"两个动作。这是 §2 "约定下沉到脚本"原则的极端应用。
    - **smoke 验证**：临时 `_smoke_uniform_bubble.py` 跑过 0/1/2 候选三场景，1 候选场景从"直接用"改成"`needs_selection` + exit 0"行为正确，提交前已删。

22. **stdout 必须用 `___SARA_RESULT_V1___` 信封 framework 才认（2026-05-09，#21 修完才发现）**：#21 上线后 LLM 终于会调脚本了，**脚本也输出了正确的 `success=true / needs_selection=true / available_files=[...]` JSON**，但前端 FileSelector 气泡还是不弹 —— 截图显示 SARA 把整段 JSON 当成普通工具输出文本贴在对话里，前端 `ChatPanel.js:666` 的 `if (res.needs_selection && res.available_files)` 一直是 false。
    - **根因**：`agent/subprocess_tool.py::extract_envelope` **只**认 `___SARA_RESULT_V1___{...}` 这一种行格式，没前缀的裸 JSON 行**全部当人类可读文本保留**，结果 `ToolResult.data = None`，前端 SSE `tool_result` 事件的 `data.result` 也是 None/empty，所有 `res.<结构化字段>` 全是 undefined。这条契约 NOTES.md §4 第 91 行（"output 镜像"那条）2026-04-24 就提过 —— 但 #20 plan 漏看了，全是 `print(json.dumps(...))` 裸 JSON。
    - **修复**：`timesync_extract.py` 顶部新增 `SARA_ENVELOPE_PREFIX = "___SARA_RESULT_V1___"` 常量 + `_emit_envelope(payload)` helper，**所有** `print(json.dumps(...))` 调用点（4 处：`_emit_needs` / `_emit_needs_selection` / main 的 success 末尾 / main 的 except）全部走 helper。
    - **smoke 验证**：临时 `_smoke_envelope.py` 直接 import framework 的 `extract_envelope` 跑 round-trip：`run_with(candidates) → extract_envelope(stdout) → assert data.success / data.needs_selection / data.available_files`，0/1/2 候选三场景全过。验证完删除。
    - **教训**：所有 skill 脚本的"对 framework 的结构化输出"必须 envelope 前缀。NOTES §4 那一条要从"output 镜像"小节里抽出来升格成单独条目（以后写新 skill 时第一眼能看到）—— 见这条本身。还要查 `apply` / `codegen` 是不是也漏了信封（#21 之前 apply 的 needs_pver / needs_variant 流程其实可能也存在同样的"前端渲染不出"问题，只是用户从未走到那条路径所以没暴露）。**待办**：审一遍 `timesync_apply.py` / `timesync_codegen.py` 所有 `print(json.dumps(...))`，统一改 envelope。

23. **framework bug：`from_legacy` 漏平铺 envelope 里的 selector flag（2026-05-09，#22 修完才暴露）**：#22 给 `timesync_extract.py` 加了正确的 `___SARA_RESULT_V1___` 信封后，`subprocess_tool` 也能正确把 envelope 解析到 `ToolResult.data`。但用户截图前端**还是不弹气泡**，把 JSON 当文本贴出来。
    - **根因（端到端追了半个 framework）**：`run_skill_script` 返回 `ToolResult` → `_execute_single_tool` 调 `tool_fn.invoke()` → `_coerce_to_tool_output` → 因为 `ToolResult` 有 `success`+`message` 属性，走 `ToolOutput.from_legacy(legacy)` 分支（`agent/tool_output.py:58`）。`from_legacy` 把 envelope **整包**塞到 `ToolOutput.data`，**但完全忽略** envelope 里的 `needs_selection / available_files / needs_confirm` —— 这些 flag **永远不会**被平铺到 `ToolOutput` 顶层。结果 `to_dict()` 输出 `{success, message, data: {needs_selection: true, available_files: [...]}}`，前端 `ChatPanel.js:666` `if (res.needs_selection && res.available_files)` 永远 false（实际数据在 `res.data.needs_selection`）。
    - **副作用：`timesync_list_variants.py` 同样的气泡机制其实从没真 work 过** —— 它用裸 JSON `print(json.dumps(...))` 没信封，`extract_envelope` 找不到 → `data=None` → 同样 `from_legacy` 也输出 `needs_selection=False`。SKILL.md §3 codegen 章节"框架会渲染成可点击气泡"是基于错误假设写的。
    - **修复**：`agent/tool_output.py::from_legacy` 加 `isinstance(envelope, dict)` 检查后从 envelope 抽出 `needs_selection / available_files / needs_confirm` 平铺到 `ToolOutput` 顶层（跟 `_coerce_to_tool_output` dict 分支 line 175-183 行为对齐）。**这是真正的 framework bug**，所有 skill 的 selector 气泡机制都受益（修完 list_variants 也得加信封才能 work，但至少机制通了）。
    - **smoke 验证**：临时 `_smoke_e2e_after.py` 跑 4 场景：① 真实 `timesync_extract` → 顶层 needs_selection=True ✓；② list_variants → 仍 False（暴露另一个 bug：脚本没用信封）；③ 合成 envelope → 平铺正确；④ envelope 无 flag → 不污染普通路径（regression 守住）。验证后删除。
    - **越界但必要**：用户原约束是"不要改 skills 之外"，但本次 bug 在 framework 端 skill 完全无法绕过（试过 hook 注册路径——framework `load_skills` 不会自动 import skill 内 Python 模块，docs 里写的"skill 第一次激活时自动注册 hook"是没实现的字面承诺）。改 `agent/tool_output.py` 5 行是唯一干净的修法，且影响是**所有 skill 受益**，没有副作用。
    - **教训**：framework 的"两条路径处理同一类输入"模式（`_coerce_to_tool_output` 的 ToolOutput / ToolResult-like / dict 三分支）很容易出现"一条路径处理 X，另一条路径漏处理 X"的对齐 bug。**对外契约里出现的字段（needs_selection / available_files / needs_confirm）必须在每条入口路径上都被显式抽出**，不能依赖"data 反正会带过去"。本次给 `from_legacy` 补对齐，类似的 bug 应该在 `tests/test_subprocess_envelope.py` 里加一条 `test_from_legacy_promotes_selector_flags` 守住，但本轮节奏太紧没加（待办）。

24. **DOCX 也加页码范围（2026-05-09）**：用户反馈"对所有文件都加页码范围选择，不要局限于 pdf"。**经过商量**确定语义为"有页码概念的文件（PDF + Word）才加范围，文本文档（TXT/MD/EML/MSG）保持全文解析"，前端跨界改动用户在 `docx_strategy=A_w_pagebreak` 选择时已隐含授权（守则 §7）。
    - **doc_parser.py 改动**：`_parse_docx(path, page_range=None)` 新参数。Pass 1 扫 `body_elements` 给每个赋页号（基于累计的 `<w:lastRenderedPageBreak/>` + `<w:br w:type="page"/>` 计数）；Pass 2 按 page_range 过滤后输出。**关键 fallback**：当 `total_pages == 1` 即文件没任何 break 标记时（LibreOffice/pandoc 导出常见），自动退化为全文解析并 log warning，**不会**因为 page_range 没匹配到而返回空 —— 这是 doc_parser 历史上"宁可多给也不给空"的契约。
    - **`_W_NS` / `_docx_count_page_breaks` helper**：抽出来便于复用 + 让两种 break 类型一目了然。`<w:lastRenderedPageBreak/>` 是 Word 自动分页留的"渲染快照"，**可能偏 1-2 页**（取决于上次保存时的字体/页边距）；`<w:br w:type="page"/>` 是用户主动 Ctrl+Enter 的硬分页，**100% 准确**。
    - **timesync_extract.py 改动**：`_PAGINATED_EXTS = (".pdf", ".docx", ".doc")` 常量替代之前的 `endswith(".pdf")` 单一判断。`--pages` 嵌入到 `--input` 时只对这三种扩展生效，eml/msg/txt/md 静默 pass-through。
    - **前端 ChatPanel.js 跨界改动**：`_isPaginated(path)` 正则 `/\.(pdf|docx|doc)$/i` helper，line 124 `hasPdf` → `hasPaginated`、line 155 `endsWith(".pdf")` → `_isPaginated(f.path)`。step=pages 气泡的 placeholder 区分 PDF（"页码范围，如 1-50..."）和 Word（"页码范围，如 1-50（**Word 页码近似**，留空=全部）"）—— 让用户看到 Word 页码不准的弱保证。这次改动**只动了 ChatPanel.js 的 FileSelector 组件**，不影响其它 skill 的任何 UI 路径，符合守则 §7 "不能对其他 skill 产生负面影响"的硬要求。
    - **SKILL.md §2 同步重写**：明确"分页文档"包含 PDF + DOCX/DOC、文本类不显示输入框 + 一张准确度对照表（PDF 100% / Word 近似 / 文本 N/A）。
    - **smoke 验证**：临时 `_smoke_docx_pages.py` 跑 3 场景：① mock docx 有硬分页 → page_range 切片正确 + bracket 语法 `file.docx[1]` 路由通；② mock docx 无 break → 自动 degrade 全文（fallback 守住）；③ `--pages 10-20 --input "a.pdf,b.docx,c.txt"` → PDF/DOCX 嵌 `[10-20]`、TXT 不嵌。S2 第一次跑发现 docstring 承诺了 fallback 但代码没写，补完再跑过。同时 `_smoke_regression.py` 验证 #23 framework 修复仍 work（needs_selection True、available_files=2）。两个 smoke 验证完都删掉。
    - **遗留**：DOC（旧版二进制 `.doc`）实际上 `python-docx` 不能读，会抛 `PackageNotFoundError`。`parse_document` 把 `.doc` 路由到 `_parse_docx` 是历史遗留——同事如果真上传了 `.doc`，extractor 会抛错，需要 LibreOffice 转 `.docx` 后重试。SKILL.md 没特别提，因为目前没遇到过 `.doc` 用户。

25. **多文件冲突解决：弹窗 + 临时对比 Excel + 自动清理（2026-05-09）**：用户原话"多个需求文档对同一参数配置不符时弹窗询问采用哪个，可以对每个需求文件独立临时生成一个方便对比参数的文件，最后自动删除"。**经过四组 AskQuestion 商量**，敲定 B+1+a+i 配置（NOTES.md §8 守则 §7 合规跨界改动）：粒度 B = (TimeBase/Domain, 容器, 参数) 三元组；UI 1 = 逐个 needs_confirm 弹窗，复用 ConfirmGenerate 加 dynamic 按钮；生命周期 a = 用户选完即删；调度 i = 两次 tool_call（实际上是 i 的"磁盘 session 文件"务实变体，避免重跑 LLM extract）。
    - **新增 `TimeSync/_conflict.py` 公共模块**：`detect_conflicts(per_file_dicts, tb_key)` 返回冲突列表（按 (kind, k1, k2, param) 稳定排序）；`apply_resolutions(per_file_dicts, conflicts, resolved, merge_fn, tb_key)` 把 last-wins 合并 + 用户选择叠加；`build_prompt` / `build_choices` 渲染单个冲突的 ACTION REQUIRED 文本和按钮列表；`save_state` / `load_state` / `cleanup_session` 管理 `<system_temp>/timesync_<sid>/conflict_state.json` 这个磁盘 session。`_normalise(v)` 把 `5` / `"5"` / `" 5 "` 当同值，`None` / `""` / `"null"` 当缺失（避免 LLM 大小写或空格误差冒充冲突）。StbM 用 `tb_key="time_bases"`，CanTSyn 用 `tb_key="time_domains"`，**两边脚本通过同一个 _conflict 模块**。
    - **extractor 重构（StbM + CanTSyn 镜像）**：`extract_params_from_files` 现在返回**两种形态**之一：① `{_action: "success", _excel_path, ...merged_dict}` 表示无冲突直接合并完成；② `{_action: "needs_conflict_resolution", module, _conflict_payload: {sid, prompt, choices, progress, tmp_files}}` 表示要弹窗。新增 `continue_with_pick(sid, pick)` 处理用户选择（pick 是 file_idx 或 -1 表示跳过）、`finalize_extraction(sid)` 应用所有 resolved + 写最终 Excel + 删 tmp 目录。
    - **临时对比 Excel**：`_write_per_file_excels(per_file_dicts, input_files, tmp_dir, baseline_arxml)` 复用现有 `_save_excel` 给每份 per_file_dict 各写一份 Excel 到 `<tmp>/req<i>_<source-stem>.xlsx`。**关键：固定文件名 stem 取自 `Path(src).stem`**，所以路径里嵌的 `[1-50]` 页码范围要先 `split("[", 1)[0]` 剥掉再算 stem，否则文件名里会带 `]` 等非法字符。
    - **CLI: 加 `--resolution-id` + `--pick` 参数**。main() 顶部检测 `args.resolution_id` 不空 → 调 `_handle_continuation(sid, pick)` 走 continuation 路径（**不**重新 LLM extract，从 conflict_state.json 读 per_file_dicts），分发到对应 module 的 `continue_with_pick`。`_FLAG_ALIASES` 加 `--resolution_id` / `--sid` / `--session-id` / `--choice` / `--choose` 等容错。
    - **新 emit helper `_emit_needs_conflict_resolution(module, payload)`**：把 build_prompt 输出包成 `success=true + needs_confirm=true + conflict_resolution={sid, choices, progress, tmp_files}` envelope。**关键：用 `success=true`（跟 needs_selection 同款），而不是 needs_input/module 那种 `success=false`** —— 因为前端 `evt === "tool_result"` 路径才能渲染 ConfirmGenerate（同 #20 第 1 条契约：success=false 会走 fail handler）。
    - **前端 ChatPanel.js 跨界改动（守则 §7 商量过）**：
      - `ConfirmGenerate({prompt, choices, conflictResolution, onChoose, ...})`：传了 `choices` 走 conflict 模式（N 个 dynamic 按钮 + 进度标签 `冲突 3/12` + tmp_files 文件名预览 + 琥珀色边框区分 apply 模式 + **取消自动倒计时**——倒计时在冲突模式下风险大，用户必须明确选）；没传 `choices` 走旧 ARXML 确认模式。
      - `handler` 看到 `res.needs_confirm` 时检测 `res.conflict_resolution`：有 → 把 `choices` / `conflictResolution` 塞进 message 对象 + **不再附带"✓ 提取完成"的 tool 气泡**（冲突中场不是完成事件）；没有 → 旧路径。
      - `onChoose(pick)` 调 `handleSend("[CONFLICT_RESOLVE sid=xxx pick=N] 请用 timesync_extract.py --resolution-id=xxx --pick=N 继续提取流程。")`——**特殊前缀 + 完整命令模板** 双保险：SKILL.md §3.1 教 LLM 看到这种 user message 立即调脚本；即使 LLM 漏看，message 里直接写明命令也方便用户人肉看出 LLM 没动作。
      - **零负面影响其它 skill**：所有改动都在 timesync 自家的 ConfirmGenerate 组件 + handler 分支，nvm/dbc 等其它 skill 既不传 choices 也不传 conflict_resolution，行为完全等同改动前。
    - **状态持久化**：`conflict_state.json` 含 `version=1`、`sid`、`module`、`source_files`、`output_dir`、`baseline_arxml`、`config_profile`、`per_file_dicts`（完整 LLM 提取结果，最大 ~MB 级）、`conflicts: list`（按稳定字符串排序）、`resolved: {str_idx -> picked_file_idx | -1}`、`tmp_excels: list[str]`。一行一段 JSON dumps（indent=2）方便 debug。`load_state` 找不到文件抛 `FileNotFoundError`（可能 sid 过期或被另一进程清理），`_handle_continuation` 把异常包装成 `success=false + error` envelope 让用户看到清晰错误。
    - **smoke 验证**：临时 `_smoke_conflict.py` 跑 4 场景：① detect_conflicts 三元组识别 + 无冲突 short-circuit；② apply_resolutions 改写 merged dict；③ continue_with_pick 多冲突逐个走完返回 finalize；④ finalize 之后 cleanup_session 把 tmp 目录删掉。还跑 #21~#24 regression 验证 framework 链路 + docx 页码不被新代码打破。验证完删除。
    - **遗留 / 待办**：① conflict 模式下 docx/PDF 单元格 diff 高亮的颜色和最终 Excel 一致，因为 `_write_per_file_excels` 直接复用 `_save_excel`；② `requirements` 行不参与冲突检测（粒度 B 没法定义，REQ-ID 不去重的策略已经覆盖）；③ `--pick -1` 走 last-wins，但 `apply_resolutions` 是先 last-wins merge 再覆盖 resolved，所以 -1 等于"什么都不做"，符合预期；④ 用户中途关闭 SARA → tmp 目录留在 `%TEMP%` 等 OS 清理（接受）；⑤ 同时间多用户、多并发场景未测，但 sid 用 8 位 uuid hex 碰撞概率足够低；⑥ tests/test_subprocess_envelope.py 没加 conflict_resolution payload 的 framework 集成测试（继承 #23 待办）。

26. **baseline ARXML 选择气泡 + Demo template（2026-05-09）**：用户原话"增加个手动选择的机会，先按当前方法选择，但是需要弹气泡询问文件是哪个，默认就选当前识别，其他选项包括其他 ARXML 文件名，以及必须加一个 Demo 选项，用于没有 ARXML 基准时采用一个 Template ARXML 作为基准"。**经过 2 组 AskQuestion 商量**敲定 scope=A（仅 extract 阶段弹）+ template_seed=A（直接复制 ZEEKR 那两份当种子）+ 复用 #25 ConfirmGenerate dynamic-buttons 架构。
    - **新建 `skills/cubas_timesync_workflow/template/`**：
      - `EcucValues_StbM_Template.arxml`（14988 bytes）摘自 `workspace/HorizonJ6/ZEEKR/CC1E/ETAS/Input/StbM_EcucValues.arxml`
      - `EcucValues_CanTSyn_Template.arxml`（171051 bytes）摘自同目录 `CanTSyn_EcucValues.arxml`
      - `README.md` 注明这两份是 ZEEKR-flavoured 种子（含真实 TimeBase 名等业务参数），真要做"通用骨架"可以手工把 IDENTIFIER / 各种 REF 清空。Demo 用途下"Diff CHANGED 显示 ZEEKR 旧值"是可接受的副作用——用户拿到全新项目时至少能跑通流程而不是整个 Excel 列空 baseline。
    - **新建 `TimeSync/_baseline_pick.py` 公共模块**：跟 `_conflict.py` 平级，独立的 session 目录前缀 `timesync_baseline_<sid>`（避免跟冲突 session `timesync_<sid>` 混淆）。提供 `scan_candidates(module)` / `build_prompt` / `build_choices` / `make_session_id` / `session_tmp_dir` / `save_state` / `load_state` / `cleanup_session` / `snapshot_args` / `restore_args` / `resolve_pick`。`scan_candidates` 返回 4 类候选（auto / other / demo / no_baseline），各类同时包含 `kind` / `path` / `label` / `filename` 字段方便前端 / SKILL.md / log 都能复用。`NO_BASELINE_SENTINEL = "__no_baseline__"` 字符串标记"用户选了不要 baseline"，由 `resolve_pick` 翻译成 `False`（跟 `_baseline_arg(args)` 现有约定一致）。
    - **CLI 改动 `timesync_extract.py`**：
      - 新参数 `--baseline-pick-id <sid>` + `--baseline-pick <N>` （**故意跟 conflict 用的 `--resolution-id`/`--pick` 区分**——避免 LLM 把两种 sid 串错路由）。`_FLAG_ALIASES` 加 6 个容错（`--baseline-id` / `--baseline-sid` / `--baseline_pick_id` / `--baseline-session` / `--baseline_pick` / `--baseline-choice`）。
      - main() 加两段 continuation 检测：先检 `--resolution-id`（#25 conflict）再检 `--baseline-pick-id`（#26 baseline）。两条 continuation 走完都不会再往下落到 first-call 路径。
      - first-call 路径在 `args.input` 拆分完 + `_run_*` 调用之前插入 baseline 触发：`if not args.baseline_arxml and not args.no_baseline: _emit_needs_baseline_pick(args); return`。**触发位置故意放在 input 已经定型之后**——这样 baseline 气泡能准确知道用户挑了哪些需求文档，可以在 prompt 里列出来。
    - **新 helpers `_emit_needs_baseline_pick(args)` / `_handle_baseline_continuation(sid, pick)`**：
      - emit 走信封 `success=true + needs_confirm=true + baseline_pick={sid, choices, default_index}`，跟 `_emit_needs_conflict_resolution` 风格对齐。
      - resume 时 `restore_args` 把原始 args namespace 复原 + 注入 `baseline_arxml=<picked_path>` 或 `no_baseline=True`，然后**直接调** `_run_stbm` / `_run_cantsyn` —— **不再走完整 main() 流程**避免无限循环（first-call 触发分支会再次问 baseline）。conflict-resolution 流程在 resume 后的 extract 里照常起作用，因为 `extract_params_from_files` 内部检测冲突的逻辑不依赖 args 是从 first-call 来的还是 resume 来的。
    - **前端 ChatPanel.js 跨界改动（守则 §7 商量过 2 组 AskQuestion）**：
      - `tool_result` handler 把 `res.baseline_pick` 跟 `res.conflict_resolution` 平级处理：两个 payload **互斥**（一次气泡只发一种），都通过同一个 `choices` 数组喂给 `ConfirmGenerate`。`baseline_pick` 也算 mid-flow 不发 "✓ 完成" tool 气泡（跟 conflict 同样的"不要误导用户"）。
      - render 给 ConfirmGenerate 多传 `baselinePick` prop。
      - `onChoose(pick)` 回调按 `m.baselinePick` 还是 `m.conflictResolution` 来分发前缀（`[BASELINE_PICK ...]` vs `[CONFLICT_RESOLVE ...]`）。**baseline 前缀的 user message 额外写明"不要传 --module / --input / --baseline-arxml"**，因为 LLM 看到原始 user 话题里有"提取 cantsyn 参数"很容易把 module/input 都重复传过来反而坏事。
      - `ConfirmGenerate` 组件本体不动 —— `choices` 字段已经在 #25 加过，新流程零组件改动，只新加一个 prop。
      - **零负面影响其它 skill**：所有改动都在 timesync 自家 confirm-role 分支，nvm/dbc 既不传 baseline_pick 也不传 conflict_resolution，行为完全等同改动前。
    - **气泡时机协调**（重要！）：一次完整的多文件 extract 现在最多走 3 段对话：
      1. **FileSelector**（#21）—— 用户没传 `--input` 时弹，选需求文档 + PDF/DOCX 页码
      2. **baseline pick**（#26）—— args.input 已定型后弹，选 baseline ARXML
      3. **conflict resolution**（#25）—— LLM extract 之后逐个解决参数冲突
      
      三个气泡 sid 完全独立、tmp 目录前缀不同（`timesync_<sid>` vs `timesync_baseline_<sid>`），无嵌套风险。
    - **smoke 验证**：临时 `_smoke_baseline.py` 跑 6 场景：① scan_candidates 返回 4 类候选顺序正确；② first-call 不传 `--baseline-arxml` 时 emit `needs_confirm + baseline_pick`，state.json 落盘正确；③ continuation `--baseline-pick-id <sid> --baseline-pick 0` 注入 picked path 后调真正 extract（mock `_extract_pipeline` 验证 baseline_arxml 透传）；④ pick = Demo template index → baseline_arxml 是 template 路径；⑤ pick = "不要 baseline" sentinel → baseline_arxml=False；⑥ regression：`--baseline-arxml <path>` 显式传时跳过气泡 + #21/#25 链路仍 work。验证完删除。
    - **遗留 / 待办**：① 当前 `[Demo]` template 是 ZEEKR-flavoured，diff 列会显示 "CHANGED" 满天飞，可考虑后续手工清空 IDENTIFIER 字段；② `_handle_baseline_continuation` 直接调 `_run_stbm` 跳过了 `_normalise_argv` 等 main() 早期处理，但因为 args 是从 snapshot 复原的（之前已经 normalise 过），这是预期；③ baseline 选择目前只在 extract 阶段，apply / codegen 仍走旧 needs_arxml 失败路径（plan scope=A）；④ 暂不做内容嗅探（不读 ARXML 看里面 DEFINITION-REF），仅靠文件名 fuzzy 匹配。

27. **FileSelector 提交后 LLM 伪造 apply 气泡 — hallucination 修复（2026-05-11）**：用户上线 #26 baseline 气泡当天就遇到一个意外现象——选好需求文件后弹了**两个**气泡：先一个 5s 倒计时的 "是否直接生成 ARXML？/ Excel: -" 经典 apply confirm，再一个真正的 baseline 选择气泡。用户原话"步骤错了，不应该这时候问 ARXML"。
    - **根因（不是脚本，是 LLM 幻觉）**：FileSelector 旧措辞 line 948 写的是 `"使用 cubas_timesync_workflow skill，input_file: " + parts.join(",")`。这条 user message 完全没说"动作"是什么——没有 `extract`、没有 `module`、没有 `timesync_extract.py` 脚本名。LLM 只看到"用 cubas_timesync_workflow skill 处理这些文件"就猜成"既然有 input 了下一步该 apply 了"，**自己造了一个 needs_confirm payload 直接吐回 assistant 消息**（注意 `Excel: ""` 字段是空的，证明它没真的调脚本，纯属 hallucination）。同时 LLM 也（正确地）调了 `timesync_extract.py`，所以两个气泡同时出现。
    - **修复（A + B 两件套，都改 FileSelector 提交后这个分叉口的措辞）**：
      - **A. 前端 `web/static/js/components/ChatPanel.js` line 948 改措辞**（守则 §7 跨界改动，用户授权）：旧文 `"使用 cubas_timesync_workflow skill，input_file: ..."` → 新文 `"已选好需求文件，请继续执行 timesync_extract.py 提取参数。input: <files>。本轮只走 extract（产出 Excel），不要触发 apply / 生成 ARXML 流程。"`。**关键 3 个变化**：① 明确写"继续执行"暗示这是上一步的延续而不是新任务；② 写明工具名 `timesync_extract.py`；③ 反向防呆"不要触发 apply / 生成 ARXML 流程"——即使 LLM 想犯老错也被这条警告堵住。
      - **B. SKILL.md §1 末尾加【最高优先级硬规则 — FileSelector 提交后】**：复述前端发出的 user message 模板（"已选好需求文件，请继续执行 timesync_extract.py..."），列 4 条必做/严禁：必发 `timesync_extract.py` tool_call、严禁吐 `needs_confirm` / 询问"是否生成 ARXML"、严禁调 `timesync_apply.py`、后续走 §3.2 baseline + §3.1 conflict。形式跟 §3.1 / §3.2 现有的 `[CONFLICT_RESOLVE ...]` / `[BASELINE_PICK ...]` 硬规则对齐，三个气泡的 LLM 行为现在都有标准化的硬规则护栏。
    - **没改的部分**：① 没加前端兜底（"`excel_file` 为空 + 无 conflict_resolution + 无 baseline_pick → 静默丢弃 needs_confirm"）—— 这种防御性代码会掩盖未来真正的脚本 bug，留给以后再考虑；② 没改 ConfirmGenerate 组件本体；③ 没改任何脚本逻辑——脚本一直是对的，错的只是 user message 的引导措辞 + LLM 行为护栏。
    - **`web/` 改动的 regression 担保（守则 §7 必做）**：line 948 这条路径写死了 `"cubas_timesync_workflow"` / `"timesync_extract.py"` 字符串，**只服务 timesync 一家**。其它 skill（nvm/dbc 等）即使将来用 FileSelector 也走自己的代码路径不复用此分支，这次改 user message 文案对其它 skill **零影响**。
    - **同 skill 路径的 regression（差点遗漏，已修）**：检查 `needs_selection` 调用方时发现 **`timesync_list_variants.py`（codegen 阶段选 AEEE variant）也复用同一个 FileSelector + 同一个 onConfirm 回调**——它把 variant 名（`Zeekr_CC1E` 这种纯字符串无扩展名）通过 `available_files` 字段回传，前端用同一个 `role: "selector"` 渲染。如果按修复 A 的 raw 文案"已选好需求文件，请继续执行 timesync_extract.py..."，codegen 选完 variant 后会被强行带回 extract 流程，是 #27 修复**自带的隐藏回归**（其实旧文案 `"使用 cubas_timesync_workflow skill, input_file: <Zeekr_CC1E>"` 在 codegen 场景也不对，但因为旧文案模糊到 LLM 还能凭 history 蒙对，没人发觉）。
      - **修法（line 948 onConfirm 内分流，无需改脚本端协议）**：路径形态启发式 `looksLikeDocPath = /[\\/]/.test(p) || /\.(pdf|docx?|eml|msg|txt|md)(\[|$)/i.test(p)`。命中 → extract 文案；未命中（说明是 variant 名）→ "已选好 variant：<name>。请继续执行 timesync_codegen.py 生成代码（首次配置时记得带 --save 一次性持久化 PVER + variant）。" 文案。两条文案都遵循"动作语义自带"的原则。
      - **为什么不走 envelope 协议**（多带个 `selector_flavor` 字段）：那要改 `timesync_extract.py` + `timesync_list_variants.py` + `ChatPanel.js` 三个文件的协议，且会让现有 envelope 多一个字段（其它脚本不感知就要加默认值），ROI 不如纯前端启发式。如果将来 selector 用例增多再升级到协议字段。

    - **【part 2 — 才是真正的根因 + 真正的修法（2026-05-11 下午发现）】**：上面 part 1 的 A + B 双修都做完之后，**问题继续复发**——用户截图显示 "是否生成 ARXML？" 紫色 30s/28s 倒计时假气泡仍然在 baseline 选择气泡之前出现。重新审视证据链才发现 part 1 的根因诊断**完全错了**——根本不是 LLM 幻觉。
      - **真正的证据链**（依次推翻 LLM hallucination 假说）：
        1. `agent/graph_nodes.py::progress_reporter` line 665-675 在 `tool_result.needs_confirm = true` 时返回 `skip_respond=True`，**LLM 收到 tool_result 后被截断，根本没机会再吐内容**。所以"假气泡"必定来自一次真实 tool_result，不是 LLM 自由发挥。
        2. 全仓 grep `needs_confirm.*True`：**只有 `_emit_needs_conflict_resolution` + `_emit_needs_baseline_pick` 两处**，且都附带完整的 `confirm_prompt + conflict_resolution / baseline_pick` payload。脚本端没有"发裸 needs_confirm" 的可能。
        3. 那紫色 fallback 文案 "是否直接生成 ARXML？" 哪来的？答案在 `ChatPanel.js` line 749：`content: res.confirm_prompt || "是否直接生成 ARXML？"`。**意味着 `res.confirm_prompt` 在前端读到了 undefined**！同理 `res.excel_file = undefined → "Excel: -"`，`res.baseline_pick = undefined → 走默认 ConfirmGenerate（不进 dynamic-buttons 分支）`。
        4. 为什么前端读不到 `res.confirm_prompt`？看 `agent/tool_output.py::ToolOutput` 字段定义 + `to_dict()` —— 顶级**只有** `success / message / output_files / data / needs_selection / needs_confirm / available_files`。而 `agent/tool_registry.py::_coerce_to_tool_output` line 175 把 envelope 里所有非 known 字段都塞进 `data` 子对象（line 169 `extras = {k: v for k, v in raw.items() if k not in known}`）。所以 timesync extract 输出的 `confirm_prompt / baseline_pick / conflict_resolution / module / summary_line` 全在 `res.data.X` 不在 `res.X`。
        5. `web/chat_handler.py` line 379 / 504 直接 `tool_result` 对象塞 SSE event 的 `result` 字段——前端拿到的 `data.result` 形状跟后端 `state["tool_result"]` 一模一样。前端读 `res.confirm_prompt` 当然 undefined。
      - **同一个 tool_result 的两条渲染路径**：
        1. backend `progress_reporter` 拿到完整 tool_result（含顶级 `message="[ACTION REQUIRED] 请选择本次 cantsyn 提取的 baseline ARXML"`），拼出 `⚠️ {label} 需要确认\n\n{prompt_text}` 的 AIMessage → 这是**白色"⚠️ ... 需要确认"那个气泡**。`message` 字段是 ToolOutput 顶级字段（不在 data 里），所以这条路径完整渲染没问题。
        2. frontend `ChatPanel.js::tool_result` 拿到 SSE event，看到 `res.needs_confirm = true` 但读不到任何业务字段 → ConfirmGenerate 全部 fallback → 这是**紫色"是否生成 ARXML？" + Excel: - + 30s 倒计时那个气泡**。同一帧 / 同一秒出现在白色气泡旁边。
      - **为什么 baseline 气泡仍然显示文字**：因为白色气泡用的是顶级 `message` 字段。最终用户能看到 baseline 候选**纯属侥幸**——顶级 `message` 字段在 `_emit_needs_baseline_pick` 里被设成 `prompt`（即 `[ACTION REQUIRED] 请选择本次 ... baseline ARXML。Session id: <sid>`），所以 progress_reporter 的"⚠️ 需要确认"AIMessage 误打误撞把候选信息带过去了。但**真正的 baseline_pick choices 数组**还是没 promote 到前端，所以 dynamic buttons UI 也根本渲染不出来——用户看到的 baseline 气泡只有文字、点不了。这次截图里 baseline 气泡看似正常但实际上**功能也是坏的**，只是用户没点到才没暴露。
      - **为什么 part 1 的 A + B 修不上根**：A 改 user message 文案、B 加 SKILL.md 硬规则——两条都假定 LLM 是问题源，但根本就不是。LLM 的行为在 progress_reporter 截断后已经被锁死了，再怎么改 user message / 硬规则都触不到这条 bug。
      - **真正的修法 D（前端兜底读 `res.data?.X`）**：`web/static/js/components/ChatPanel.js` line 729-757 段，新增 `const dataObj = (res.data && typeof res.data === "object") ? res.data : {}` + 把 `res.confirm_prompt / res.baseline_pick / res.conflict_resolution / res.excel_file / res.arxml_file / res.module / res.output_files` 全部改成 `res.X || dataObj.X || fallback`。**先读顶级再读 data**——这样如果未来 `agent/` 把这些字段也 promote 到顶级（修法 B 选项）也能 forward-compatible，不用再回头改前端。
      - **为什么不改 `agent/graph_nodes.py` 把字段 promote 到顶级**（修法 B）：用户原话"用不影响其他 SKILL 的方法"。改 `_serialize_result_for_event` 的 promote 列表会动到所有 skill 共享的 SSE 序列化路径——理论上 promote 这些字段对其它 skill 是无害的（它们不发这些字段所以无差），但 skill 之间共享的 envelope schema 是 stability 关键，不动。前端兜底是"对齐两条已存在路径行为"风险最低的修法（参考 #23 案例）。
      - **regression 担保（守则 §7）**：
        - 其它 skill **不发** needs_confirm → 不进 line 729 分支，**行为完全不变**。
        - 其它 skill **发** needs_confirm 但不带 baseline/conflict/excel（理论场景，目前没用例）→ 顶级和 `res.data` 双双没字段 → 仍 fallback 到 "是否直接生成 ARXML？"，**行为不变**。
        - timesync 发 needs_confirm + baseline_pick / conflict_resolution（在 data 里）→ ✗ 假气泡 → ✓ 正确气泡。这是**唯一行为变化**。
      - **part 1 已做的改动是否回滚**：①前端 line 948 文案明确化（A）—— **保留**，"动作语义自带"原则仍然有用，且修了 codegen variant 选择那条 regression；②SKILL.md §1 末尾的硬规则（B）—— **保留**，是防御性约束，即使 LLM 不再触发主因也能挡住未来的 LLM 行为退化。两者都不增加风险，留着比删着好。
      - **教训沉淀**：
        - **诊断技能层面**：不要急着归因到"LLM 行为"。先把信号链走通：`progress_reporter` 截断 + 脚本端只有 2 个 emit 出口 + 前端 fallback 文案唯一来源——三条事实拼起来才能确诊。
        - **架构层面**：framework 的 envelope schema 跟 skill 业务字段之间有"墙"——`ToolOutput.to_dict()` 只放 7 个顶级字段，业务字段落 `data` 子对象。skill 端不知道这堵墙，就会写出 `res.confirm_prompt` 这种"应该读得到但读不到" 的代码。**新加 `needs_*` 类气泡时务必在 ChatPanel.js 同步加 `res.data?.` fallback**，或者干脆把所有字段都嵌进 `res.data` 然后前端只读 `res.data`（这是更整洁的契约，但要改老代码）。
        - **#23 是同一类问题的子集**：当时 from_legacy 没 promote `needs_selection / available_files / needs_confirm` 到 ToolOutput 顶级，导致 ToolOutput.to_dict() 也送不出去。修法是 from_legacy 做 promote。这次（#27 part 2）是同样架构特征——promote 边界设得太窄——只是从"`from_legacy` → `ToolOutput`"换到"`ToolOutput` → SSE"另一段。可以预测**未来所有跨边界的字段** promote 都要警惕这个 pattern。
      - **smoke 验证（必须做，#27 part 1 的"smoke"漏掉了 SSE 形状这一层）**：
        - 人工：按 baseline_pick 的某个 choice 点击 → 浏览器 console 应该没有 React error → 后端应该收到带 `[BASELINE_PICK sid=... pick=...]` 前缀的 user message。
        - 人工：单个 PDF 提取（无需冲突解决）→ 应该不弹紫色假气泡，直接走 baseline 选择。
        - 人工：多文件提取触发冲突 → 应该弹冲突解决气泡（dynamic buttons），不弹紫色假气泡。
        - regression：apply 流程（"生成 StbM ARXML"）→ 应该照常弹"是否直接生成 ARXML？" 30s 倒计时（这条 apply confirm 的 envelope 是另一种形状，excel_file / arxml_file 字段直接在顶级——不，等等，apply 后的 needs_confirm 现在脚本端没有发，是某个旧路径吗？需要进一步排查 apply 路径是否有 needs_confirm，如果有，excel_file 是否在顶级。如果 apply 也走 `_emit_envelope` 就一样在 data 里）。**TODO**：如果 apply 流程也有 needs_confirm 且 excel_file 在 data 里，这次改也顺手修了它，无回归。如果将来用户报告 apply 的 confirm 不工作，先查它的 envelope 形状。

    - **【part 3 — baseline 气泡又被 LLM 绕过（2026-05-11 下午）】**：part 2 的 envelope 兜底修上线后，用户重启重测——这次紫色假气泡终于不出现了，但**baseline 气泡也压根没弹**——extract 直接走完了，最终 Excel 里默认用了自动 baseline。截图显示 "✓ cubas_timesync_workflow · timesync_extract.py" 已经吐了完整 envelope 结果，明显跳过了气泡步骤。
      - **根因**：脚本端逻辑是对的：`if not args.baseline_arxml and not args.no_baseline: _emit_needs_baseline_pick(args)`（line 1210-1212）。气泡被跳过 = LLM 第二次 tool_call 时**主动**传了 `--baseline-arxml <auto-detect path>` 或 `--no-baseline`。
      - **触发原因（part 1 修法 A 的反作用）**：part 1 给 FileSelector onConfirm 改的文案最后一句是"**本轮只走 extract（产出 Excel），不要触发 apply / 生成 ARXML 流程**"。LLM 看到"**ARXML**"字眼**广义化推理**——baseline ARXML 也是 ARXML 的一种，"不要触发 ARXML 流程"=> 自作聪明加 `--no-baseline`，"避免触发 ARXML"。LLM 安全感 + 自由发挥又坑了一次。
      - **修法（A + B 双管齐下，pin 死命令模板）**：
        - **A. 前端 line 948 文案重写（part 1 文案的 v3）**：把含糊的"不要触发 ARXML 流程"改成枚举式禁令——"第二次 tool_call **只允许** 传 `--module` 和 `--input` 两个 flag，其它 flag（尤其 --baseline-arxml / --no-baseline / --apply-arxml）一律不要传——脚本会自动弹 baseline 选择气泡，由用户从候选 ARXML 里挑一份。"。**枚举式禁令 + 正向解释**（"自动弹气泡，让用户挑"）双管齐下，把 LLM 的自由度压到最小。
        - **B. SKILL.md §1 末尾硬规则重写**：与 A 文案对齐，给 LLM 写明白完整 tool_call 模板就一条 `python <skill_path>/scripts/timesync_extract.py --module <stbm|cantsyn> --input "<逗号串原样>"`，并新增"逐项硬规则" 5 条（其中第 2 条专门列出 4 个禁止追加的 flag + 每个 flag 的禁止理由）。理由让 LLM 真"懂"为什么不能加（比如 `--no-baseline` 的"在 UI 留下可见痕迹"理由），不只是机械遵守。
      - **教训**：跨气泡 user message 的文案**不能用否定式**（"不要 X"），LLM 会把"X" 广义化引用到不该的范围。要用**正面枚举**（"只允许 A 和 B"）+ **反面具体禁令**（"特别禁止 C / D / E"），并附**每条禁令的理由**让 LLM 真正信服。这条原则 #21 「统一气泡决策」也踩过——光说"不要让 LLM 自己挑文件"不够，要写明"必须发 tool_call 让脚本弹气泡"才能堵住。
      - **smoke 验证**：人工跑一次 extract → FileSelector → **应该弹 baseline 气泡**（4 候选：auto/other/demo/no_baseline）→ 选完后才看到 envelope 结果。如果还是跳过气泡，回头检查 LLM 实际 tool_call args（看 SARA stdout 日志）。

    - **【part 4 — 聊天气泡变 30 行裸 envelope dump（2026-05-11 下午同期）】**：part 3 截图同时暴露第二个独立问题——extract 成功后聊天框显示一坨 30+ 行的纯文本：开头 `✓ cubas_timesync_workflow · timesync_extract.py` + 中间逐行 `global_params: 2 / timedomain_params: 9 / requirements: 22 / ...` + 最后一个完整 envelope JSON 代码块。看起来像调试 dump 不是用户友好的回报。
      - **根因（framework + skill 双方都有责任）**：
        1. `config/skill_behavior.yaml` 里 **cubas_timesync_workflow 一个 entry 都没有**。framework 对未注册脚本走 `progress_reporter` 通用兜底渲染（`agent/graph_nodes.py` line 785：`✓ {label}{files_part}{detail_block}{extra_data}`），不像 nvm/dbc 系列有 `respond_only: true` 走专门 formatter。
        2. `progress_reporter` 的兜底模板：`detail_block` 来自 `result.message`，`extra_data` 来自 `result.data` 完整 JSON dump。
        3. timesync_extract.py 自己又有**调试 stdout 残留**——`main()` / `_handle_continuation` / `_handle_baseline_continuation` 三处都在 `_emit_envelope(result)` 之前 `print(f"\n  Extraction complete (...): " + 逐 key dump)`。这些 stdout 被 SARA 框架收进 `ToolOutput.message`。叠加 `extra_data` 的 JSON dump，最终用户看到双份冗长内容。
      - **修法（脚本端三步，不动 framework）**：
        1. **新加 helper `_finalize_extract_envelope(result)`**（紧挨 `_emit_envelope` 定义）：
           - 计算简短一行总结：`✓ {module} 提取完成: global=N | timedomain=N | requirements=N | warnings=N → <basename> (+M more)`
           - **stderr 回显完整 key/val dump**（取代以前的 stdout `print`）——CLI 直跑脚本的开发者还是看得到详细信息，但 SARA framework 只读 stdout，所以聊天框看不到。
           - **注入 `result["message"] = summary`**（仅当原本没设）——progress_reporter 的 `detail_block` 渲染时拿到的就是这一行。
           - **删除 envelope 顶级的 verbose stat 字段**（`global_params / timedomain_params / time_domain_params / requirements / warnings / input_files_count / applied`）——`_coerce_to_tool_output` 不再把它们扫进 `data`，`extra_data` 的 JSON fence 缩到几乎为空。**保留** `module / output_dir / params_excel / output_files`——apply / codegen 后续脚本可能从结构化 key 引用。
        2. **三处 emit envelope 调用全改**：`main()` line 1229+、`_handle_baseline_continuation` line 833+、`_handle_continuation` line 708+ 三段调试 print + `_emit_envelope(result)` 全部替换成 `_finalize_extract_envelope(result); _emit_envelope(result)` 两行。
        3. **`config/skill_behavior.yaml` 加注释占位**（不加真实 entry）：解释 cubas_timesync_workflow 故意不注册的理由 + 未来回头加 `post_analysis` / `respond_only` 的指引。**没真加 entry**，因为空字典 `{}` 跟不注册行为完全等价（`load_behavior` 走 `_DEFAULT_BEHAVIOR` 兜底），加了反而误导维护者以为有什么 effective 配置。
      - **为什么不走"加 respond_only + 写 deterministic formatter"路径**：那需要在 `agent/formatters/` 新加一个 `timesync.py` formatter 模块 + 在 `agent/respond` 节点里登记路由。工作量大、跨界深，且现在脚本端三步修法已经把聊天气泡缩到 1-2 行 + 极小 JSON fence，性价比已经够。如果将来需要更精细的 chat UI 总结（比如表格化 stat、按 TimeBase 分组的折叠 list），再升级到 deterministic formatter 路线。
      - **regression 担保（守则 §7）**：
        - `_finalize_extract_envelope` 是 timesync_extract.py 内部私有 helper，其它 skill 不复用，**零跨界影响**。
        - `config/skill_behavior.yaml` 只加注释（不加 entry），yaml 文档里其它 skill 的 entry 完全不变，**零功能差**。
        - 已有的 `_emit_envelope` 调用方（`_emit_needs / _emit_needs_selection / _emit_needs_conflict_resolution / _emit_needs_baseline_pick`）**都不经过** `_finalize_extract_envelope`——这些是中间气泡，envelope 形状由它们各自的契约决定（needs_selection / needs_confirm + payload），不能被 `message` 注入或 stat 字段移除影响。
      - **smoke 验证**：人工 extract 一次成功 → 聊天框看到的应该是：`✓ cubas_timesync_workflow · timesync_extract.py | 输出: ZEEKR_CC1E_CanTSyn_<ts>.xlsx` 一行 + `✓ cantsyn 提取完成: global=2 | timedomain=9 | requirements=22 | warnings=1 → ZEEKR_CC1E_CanTSyn_...xlsx` 一行 + 一个**很短**的 ```json fence（含 `module / output_dir / output_files / params_excel`）。CLI 直跑（`python timesync_extract.py --module cantsyn --input ...`）则在 stderr 仍能看到完整 key/val 详细 dump，开发者诊断不受影响。

28. **domain-mapping 选择气泡（CanTSyn MVP，2026-05-11 下午）**：用户洞察"需求文档**永远**不会指定 ECUC TimeDomain 归属——它只描述业务规则（'心跳 100ms'）。所以 LLM 把所有'无 domain 归属'的参数都标 `TimeDomain='default'`，apply 时 cantsyn_arxml_writer 把 default 广播到所有真实 domain。问题：异构项目里这种无差别广播可能不对（一个 OEM 用 Domain_0_FRL 做前雷达，Domain_2_FrSync 做备份时基，需要不同值）"。**经过 1 组 AskQuestion + 用户拍板"必须基于源 ARXML 提取或者手动输入"敲定方案 B**（domain-mapping picker 气泡），MVP 范围**只 CanTSyn**（StbM 等验证后再扩，避免一次改太多）。
    - **设计契约**：第三个气泡，时机在 baseline pick（#26）之后、LLM 调用之前。流程变成 `FileSelector → baseline pick → domain mapping → LLM extract → (conflict)`，最多 4 段对话。
    - **新建 `skills/cubas_timesync_workflow/scripts/TimeSync/_domain_pick.py` 公共模块**（仿 `_baseline_pick.py` 结构）：
      - `scan_domains(module, baseline_arxml)` → 调 `cantsyn_arxml_writer.list_time_domains(arxml)` 解析 baseline ARXML，返回 `[{kind: "baseline", name, id, label}]`。`baseline_arxml=False`（用户在 #26 选了"不要 baseline"）→ 返回 `[]`，气泡仍弹但只显示手动输入框。
      - `WILDCARD_PICK = "*"` / `SKIP_PICK = ""` 两个 sentinel，`resolve_pick(state, pick_str)` 把 user message 里 `--domain-pick "<csv>"` 解析为 `list[str] | None`：星号 → 所有 baseline domain；空串 → None（跳过映射，apply 端旧广播兜底）；普通 csv → 名字列表。
      - state 写到 `%TEMP%/timesync_domain_<sid>/domain_state.json`（与 #25 `timesync_<sid>/` + #26 `timesync_baseline_<sid>/` 三个独立前缀，debug 时一眼能区分流程）。
      - `snapshot_args` **包含** `baseline_arxml` / `no_baseline`（与 `_baseline_pick.snapshot_args` 不同；因为 #26 已经跑完，#28 resume 后不能让 #26 气泡再次触发）；**不包含** `target_domains` 自身（resume 时由 `resolve_pick` 注入）。
    - **CanTSyn ARXML helper `list_time_domains`**：在 `cantsyn_arxml_writer.py` 新增公开 helper，复用现有私有 `_list_time_domain_containers` 扫顶层 `CanTSynGlobalTimeDomain` 容器，再在每个容器里找 `CanTSynGlobalTimeDomainId` 数值参数。返回 `[{name, id}]`，`name` 直接对应 Excel 的 `TimeDomain` 单元格内容（无翻译需要）。
    - **timesync_extract.py CLI 集成**：
      - 新增 `--domain-pick-id <sid>` / `--domain-pick "<csv>"` 两个 argparse 参数（与 #25 `--resolution-id`/`--pick`、#26 `--baseline-pick-id`/`--baseline-pick` 故意命名前缀不同，避免 LLM 跨 sid 路由错误）。
      - `_FLAG_ALIASES` 新增 8 条容错（`--domain-id` / `--domain-sid` / `--domain_pick_id` / `--domain-session` / `--domain_pick` / `--domain-choice` / `--domains` / `--target-domains`），覆盖 LLM 常见拼写漂移。
      - `main()` 加两段：①`--domain-pick-id` continuation 检测（紧跟 `--baseline-pick-id` 之后）；②first-call trigger（`if module=="cantsyn" and not target_domains_raw and not target_domains: _emit_needs_domain_pick(args)`，紧跟 `_emit_needs_baseline_pick` 之后）。
      - 加 `_emit_needs_domain_pick(args)` helper：调 `_baseline_arg(args)` 得到 baseline 值传给 `scan_domains`；emit `success=true + needs_confirm=true + domain_pick={sid, choices, default_all_checked: true, allow_manual: true, baseline_arxml}` envelope。
      - 加 `_handle_domain_continuation(sid, pick_str)` helper：load_state → `resolve_pick` 得到 `list[str] | None` → `restore_args`（把 #26 已设置的 baseline_arxml/no_baseline 一并恢复）→ 注入 `args.target_domains` → 调 `_run_cantsyn` → 处理 `_action="needs_conflict_resolution"` → 否则 `_finalize_extract_envelope + _emit_envelope`。
      - 第一次 first-call CLI 直接传 `--domain-pick` 的兜底路径：调 `resolve_pick({"candidates":[]}, raw)` 让 `*` 在没有 candidates 时退化为 `[]`（不展开）；空串/None 同样退化为 None。
    - **cantsyn_llm_extractor.py 集成**：
      - `extract_params_from_files` 加 `target_domains: list | None = None` 参数（默认 None 保持向后兼容）；同样加到 `extract_params_from_file` 单文件 wrapper。
      - 无冲突路径：`_finalize_no_conflicts(...)` 接收 `target_domains` 透传到 `_persist_excel`。
      - 有冲突路径：`extract_params_from_files` 把 `target_domains` 写入 `conflict_state.json` 的 `target_domains` 字段；`finalize_extraction(sid)` 从 state 读出再传 `_persist_excel`。
      - 新加 `_expand_default_into_targets(merged, target_domains)` helper（in-place 改 `merged["time_domains"]`）：把 `default` bucket 的内容按 container/param 复制到每个 target domain bucket 下，**已存在的值不覆盖**（exact match 优先于广播）；最后从 `time_domains` 删掉 `default`。如果 `target_domains` 为 None / [] / 空字符串，**no-op**（默认行为不变，default 行存活，apply 端走旧广播）。
      - `_persist_excel` 在写 Excel 之前调用 `_expand_default_into_targets`。后续的 `_save_excel` 看到的是已经展开后的 merged dict，所以每个真实 domain 都能自然地走 `_baseline_lookup` 的精确匹配（拿到本 domain 的 baseline 现有值，diff 计算精准）。
      - `_run_cantsyn` 加一行 `target_domains=getattr(args, "target_domains", None)` 透传。
    - **前端 ChatPanel.js 跨界改动（守则 §7 商量过 + 用户授权）**：
      - **新增 `DomainPicker` 组件**（不复用 ConfirmGenerate）：复选框 + 全选/全不选 + 手动输入文本框 + 确定/跳过映射按钮。原因：ConfirmGenerate 是按钮列表（per-pick 一个按钮），不适合多选 + 手填混合 UI；新组件保持 ConfirmGenerate 干净不变，单一职责。
      - 智能 wildcard：用户钩满所有 baseline 候选 + 没手填 → 自动发 `pick="*"` 而不是把所有名字 csv 化（user message 短、LLM 易解析、`resolve_pick` 服务端展开）。
      - `tool_result` handler 新增 `res.domain_pick || dataObj.domain_pick` 解析路径（参考 #27 part 2 的双层读取避免 envelope schema 限制）；命中后 setMessages 加 `role: "domain-picker"`，**优先于** ConfirmGenerate 路径（因为 domain_pick 不能 fallback 成 confirm bubble）。
      - 渲染分发：`m.role === "domain-picker"` → DomainPicker；onConfirm 发 `[DOMAIN_PICK sid=x pick="<csv>"]` user message（pick 值带引号防止 shell 拆词）；onSkip 发 `pick=""`。
      - **零负面影响其它 skill**：所有改动在 timesync 自家分支，nvm/dbc 等其它 skill 既不发 `domain_pick` payload 也不会落入 `role: "domain-picker"`，行为完全等同改动前。
    - **Apply 端兼容性（向后兼容关键设计）**：**故意保留**了 `cantsyn_arxml_writer.apply_params_to_arxml` 的广播逻辑作为兜底——
      - 旧 Excel（没经过 #28 picker 的）里仍有 `TimeDomain='default'` 行 → apply 端识别 → 广播到所有真实 domain。**旧用户/旧 Excel 不受影响**。
      - 新 Excel（经过 #28 picker 选了某些 domain 的）里 default 行已被展开成 N 个真实 domain 行 → apply 端按 exact match 写每个 domain，**没有 default 行**也就没有广播。
      - 用户在 picker 里点"跳过映射" → Excel 仍含 default 行 → apply 端广播兜底。
      - 这种设计让 #28 是**渐进式 opt-in**：用户/旧 Excel 不需要任何改动就能继续工作；只有当用户在 picker 里做精确选择时才走新路径。
    - **气泡时机协调（最终版）**：FileSelector → baseline pick → **domain pick (CanTSyn only)** → LLM extract → conflict resolution。三个 picker 完全独立，sid 独立，tmp 目录前缀不同（`timesync_baseline_` / `timesync_domain_` / `timesync_`），任何一个气泡过期/中断不影响其它两个。**StbM 仍走旧 3-气泡流程**（FileSelector → baseline pick → LLM extract → conflict），不会触发 domain picker——这是 MVP 范围决定，未来扩 StbM 时只需在 `_emit_needs_domain_pick` 触发条件去掉 `module == "cantsyn"` 限制 + 在 `stbm_arxml_writer.py` 加 `list_time_bases` helper（StbM 类似 `StbMSynchronizedTimeBaseIdentifier`）。
    - **MVP 边界（明确不做的）**：
      - StbM domain mapping（StbM 也有相同问题，`StbMSynchronizedTimeBase` 容器）—— 留给下次迭代，验证 CanTSyn 流程稳定后再扩。
      - LLM 看 baseline 自己映射（方案 A）—— 留作未来增强，让 LLM 先尝试自动归类，picker 仅在 LLM 输出仍含 `default` 时弹。
      - 逐参数映射气泡（方案 C）—— 粒度太细，UX 太重，暂不做。
      - 给 ConfirmGenerate 加复选框模式 —— 反而搞乱组件，DomainPicker 独立组件更干净。
    - **smoke 验证（必须做）**：
      - 【场景 1】CanTSyn + baseline 有 N 个 domain：FileSelector → baseline pick（选 auto）→ domain pick（默认全选 + 点确定，应该发 `pick="*"`）→ extract → Excel 检查每个真实 domain 都有原 default 那批参数。
      - 【场景 2】CanTSyn + baseline 有 N 个 domain，用户只钩 1 个 + 1 个手填：domain pick（钩第 1 个 + 手填 `Domain_99_NewBus`）→ Excel 检查只这 2 个 domain 有 default 参数复制，其它 domain 保留 baseline 值。
      - 【场景 3】CanTSyn + `--no-baseline`：scan_domains 返回 [] → 气泡只显示文本框 + 跳过按钮 → 用户手填 → extract 正常。
      - 【场景 4】CanTSyn 用户点"跳过映射"：发 `pick=""` → resolve_pick 返回 None → `_expand_default_into_targets` no-op → Excel 仍含 default 行 → apply 时旧广播兜底（regression 担保）。
      - 【场景 5 regression】StbM extract 流程：完全不弹 domain picker，走 FileSelector → baseline pick → extract 三段，行为等同 #26 上线后状态。
      - 【场景 6 regression】旧 Excel（含 default 行）走 apply：`apply_params_to_arxml` 广播逻辑仍生效。
      - 【场景 7 regression】#25 冲突解决在 #28 启用时：domain pick → 多文件触发冲突 → 冲突 picker 弹出 → finalize_extraction 从 state 读 target_domains → Excel 正确展开。
    - **遗留 / 待办**：① StbM 同样问题待扩；② LLM 看 baseline 自动映射（方案 A）值得做，能让大部分场景跳过气泡；③ 当 ARXML 里有的 domain 之间语义差异大时（OEM 命名约定带语义），可以让 LLM 看 baseline 名字 + 需求文档关键词做 fuzzy 匹配（"GMT" 关键词 → `Domain_*_GMT*` 候选优先勾选）；④ picker 默认全选确实保留旧广播行为，但**新用户**不知道"全选 = 广播 = 可能不对"——可以在 prompt 里更醒目地警告"全选会让所有 domain 接收同样的值，确认你需要这个行为"。

    - **【hot-fix v3 — baseline pick resume 路径漏触发 domain 气泡（2026-05-11 下午同期）】**：MVP 上线当天用户实测：FileSelector → baseline pick → **直接出 Excel**——domain mapping 气泡完全没弹。截图证据链：① FileSelector user message ✓；② baseline picker 气泡 ✓；③ `[BASELINE_PICK sid=... pick=0]` user message ✓；④ 直接看到 `✓ 工具: cubas_timesync_workflow · timesync_extract.py` + envelope JSON dump，跳过了应有的 domain mapping 气泡。
      - **根因**：`_handle_baseline_continuation`（baseline 气泡 resume 路径）在 `cleanup_session` 之后**直接调** `_run_cantsyn` / `_run_stbm`，没有像 `main()` 那样先检查 domain pick 触发条件。我加 #28 时只往 `main()` 后半段插了 trigger，**忘了 baseline picker resume 路径也是进入 extract 的入口**。同样的对称性问题——任何"中间气泡"都必须在所有进入下一阶段的路径上同步触发。
      - **修法（抽 helper 双路径共用）**：
        - 新加 `_maybe_emit_domain_pick(args) -> bool` helper（紧挨 `_emit_needs_domain_pick` 上方）：集中 4 条触发条件（cantsyn module + 无 target_domains + 无 domain_pick + 无 domain_pick_id），命中则 emit 气泡 + 返回 True 让 caller 立即 return。
        - `main()` first-call 路径改用 `_maybe_emit_domain_pick(args)` 替换原 inline 检查（同一逻辑，避免双份漂移）。
        - `_handle_baseline_continuation` 在 `cleanup_session(sid)` 之后、`_run_*` 之前**新增** `if _maybe_emit_domain_pick(args): return`。这是关键修复点。
      - **smoke 验证**：5 个 guard scenario 全过——
        - [A] cantsyn + baseline pinned + 无 target_domains → 触发 ✓
        - [B] stbm → 不触发（MVP scope 守卫）
        - [C] --domain-pick CLI override → 不触发（用户已显式指定）
        - [D] --domain-pick-id mid-resume → 不触发（避免无限循环）
        - [E] target_domains 已注入 → 不触发（已经走完气泡）
      - **教训沉淀（写进 §2 设计原则）**：**任何"中间气泡"都必须在 every entrypoint 上做触发检查**，不只是 main() 主路径。具体到 timesync extract，进入 LLM 提取的入口有 3 条：① main() first-call；② `_handle_baseline_continuation`；③ `_handle_continuation`（conflict 解决 finalizer，但 finalizer 自带的 target_domains 已 saved 进 conflict_state，所以不需要触发，是 #25 设计本身的延续）；④ `_handle_domain_continuation` 自己（不需要重复触发）。下次再加新气泡（比如方案 A LLM 自动映射的兜底气泡），同样要审视所有 3-4 条入口路径。
      - **已写进代码注释**：`_handle_baseline_continuation` 那段加了 hot-fix v3 注释，引用了用户原话"还是没有问我提取的参数属于哪个 domain？"作为反向案例，下次修类似 bug 一搜就到。
      - **regression 担保**：纯抽函数 + 双路径共用，无 user-visible 行为变化；smoke 5 个 scenario 全过涵盖触发与非触发两类；StbM 路径完全未碰（[B] 守卫验证）。

    - **【part 2 — 流程顺序重排（2026-05-11 v4）】**：MVP + hot-fix v3 上线后用户实测发现两个深层问题：
      - **bug**：PDF 提 DomainId=0、Word 提 DomainId=5，最终 Excel 只显示 0（截图证据）。`_merge_results` 是真 last-wins（`dict.update`），按输入顺序 `[PDF, Word]` 应该取 Word 的 5。但实际取 0，说明 **Word 那份根本没被 LLM 提取到 DomainId 字段**——可能是 docx parse 失败 silent fallback / LLM 漏读 / 把 DomainId=5 解释成了"建一个 Domain_5 新 domain"。冲突气泡也没弹（因为 detect_conflicts 要求"≥2 文件不同非空值"，Word 那份缺失就不算冲突）。
      - **设计直觉**：用户原话"先把参数都提取到一个临时 json 或其他文件里，之后询问用户处理冲突参数，之后再问应用于哪个 domain"——明确要求**先看数据再决定**，而不是 hot-fix v3 / MVP 的"先决定 domain 再提取数据"。
      - **流程重排（用户给的 6 步契约）**：
        ```
        1. FileSelector       — 选需求文件 + 页码
        2. baseline picker    — 选 baseline ARXML (#26 不变)
        3. LLM extract        — per-file 跑 + 永远生成 tmp Excel
        4. conflict pick      — 检测到才弹 (#25 不变，但触发时机更早)
        5. domain pick        — default 桶非空 + cantsyn 才弹 (新位置！原来在 step 2 后)
        6. 最终 Excel 写盘 + tmp 清理
        ```
      - **关键代码改动**：
        - **`cantsyn_llm_extractor.extract_params_from_files` 大重构**：
          - 永远生成 per-file tmp Excels（不只是有冲突时）—— 让用户对比每个文件的提取结果，立即发现"某文件 LLM 漏读"的隐藏失败
          - 永远写一份 pipeline state 到 `domain_state.json`（包含 merged + per_file_excels + baseline + module + output_dir）
          - 不再直接调 `_persist_excel`——改成返回 `_action`，让 CLI 路由
          - 新加 `_route_after_merge(...)`：核心路由 helper，决定是 emit `needs_domain_pick` 还是直接 `finalize_with_domains`（CLI override / StbM / default 空桶 三种 skip 条件）
          - 新加 `finalize_with_domains(sid, target_domains)`：从 pipeline state 读 merged → `_persist_excel(target_domains=...)` → cleanup_session
          - 新加 `_default_bucket_non_empty(merged)` helper：检查 `time_domains["default"]` 是否有任何非空 container/param（决定是否触发 domain pick 气泡的核心条件）
          - 删除 `_finalize_no_conflicts`（其逻辑分散到 `_route_after_merge` + `finalize_with_domains` 两个新 helper 里）
        - **`finalize_extraction`（conflict 路径）改造**：不再 `_persist_excel + cleanup_session`，改成 merge → 调 `_route_after_merge` 让它决定下一步。这样 conflict resolve 完后能继续 emit `needs_domain_pick`，不会"卡在中间"。
        - **`_domain_pick.SESSION_PREFIX = "timesync_"`**（原 `"timesync_domain_"`）：跟 `_conflict.SESSION_PREFIX` 统一，conflict + domain 共享同一 sid 同一 tmp dir（`%TEMP%/timesync_<sid>/` 下并列 `conflict_state.json` + `domain_state.json` + `req<i>_*.xlsx`）。STATE_VERSION bump 到 2。
        - **`_domain_pick.STATE_VERSION` 2**：domain_state.json schema 扩展，新字段 `phase / merged / per_file_excels / module / output_dir / source_files`；旧字段 `args_snapshot / candidates` 仍可选（resume 时 `restore_args` 不会用到，因为新流程下 args 已经在 first call 跑完了，状态都在 merged 里）。
        - **`timesync_extract.py` rewire**（4 处）：
          1. 删除 `_maybe_emit_domain_pick` helper（不再需要 — domain pick 由 extractor 返回 `_action` 触发，不再在 main / baseline_continuation 里早触发）
          2. `_run_cantsyn` + `_run_stbm` 加 short-circuit：`if result.get("_action") in ("needs_conflict_resolution", "needs_domain_pick"): return result` —— 防止 `_finalise_result` 把 mid-flow result 包装成 success envelope（之前这是 #25 conflict 流程能 work 的隐藏 bug，因为 _finalise_result 构造新 dict 时丢失 `_action` 字段；幸运的是用户从没真触发过多文件冲突所以没暴露）
          3. `_emit_needs_domain_pick` 改签名：从 `(args)` 改成 `(module, payload)` —— 接受 extractor 已经构建好的 `_domain_payload`，CLI 只负责包装信封
          4. `_handle_domain_continuation` 改造：不再调 `_run_cantsyn`（避免重跑 LLM 浪费 30s），改成调 `cantsyn_llm_extractor.finalize_with_domains(sid, target_domains)` 直接写 Excel
          5. main / `_handle_baseline_continuation` / `_handle_continuation` 三处 `_action` 路由全部加 `needs_domain_pick` 分支
      - **bug 自然暴露机制**：新流程下用户在冲突气泡看到的 `tmp_files` 列表会包含**每个文件**的临时 Excel（不只冲突场景）。Word LLM 漏读 → req2_word.xlsx 几乎全空 → 用户 1 秒能定位"啊 Word 没被解析进来"，比旧流程"等到最终 Excel 才发现 DomainId=0 而不是 5"早 N 步发现。
      - **删掉的早触发路径**：原 `_maybe_emit_domain_pick` 在 main first-call + baseline_continuation 两处触发的逻辑（hot-fix v3 加的）全部删除。CLI override 路径（`--domain-pick "*"` 在 first-call 直接传）保留，由 `_route_after_merge` 的 `target_domains is not None` 守卫吞掉气泡。
      - **smoke 验证（必须做，6 个场景全过 2026-05-11 16:08）**：
        - [1] 无冲突 + default 非空 → routes to `needs_domain_pick`，per-file tmp Excel 写出 ✓
        - [2] 无冲突 + default 为空 → 跳过气泡，直接写最终 Excel ✓
        - [3] **PDF=0 vs Word=5 冲突场景（用户 bug 复现）** → conflict 气泡弹，用户 pick=1 (Word) → merged.DomainId=5 → 接着弹 domain pick → 写最终 Excel ✓
        - [4] CLI override `target_domains` 预设 → 跳过 domain pick ✓
        - [5] `_default_bucket_non_empty` 6 个 edge cases ✓
        - [6] `_domain_pick.SESSION_PREFIX` 统一为 `timesync_` ✓
      - **教训沉淀（写进 §2 设计原则）**：**多步骤工作流的气泡顺序应当遵循"先采集数据、再让用户决策"的方向**，而不是反过来。原因：
        1. 用户决策时点信息密度更大（看完冲突 + 看完 tmp Excel 才决定 domain）
        2. 隐藏的"上游漏数据"bug 在中间步骤就能被用户对比 tmp 文件看出来
        3. 流程长度可能更短（比如冲突很多但 default 桶为空，少走一步 domain 气泡）
        - 反例（旧 hot-fix v3）：`baseline → domain → extract → conflict`——用户在没看到任何参数前就被问"应用到哪个 domain"，没法做明智决策；LLM 漏读到最后 Excel 才能发现，已晚。
      - **遗留 / 待办**：① StbM 同样问题（time_bases 而不是 time_domains），新流程对 StbM 仍是旧路径（不弹 domain 气泡），等 CanTSyn 验证后再扩；② Word 漏读 bug 的根因还没单独诊断（可能 docx page range 问题 / LLM prompt 不够具体 / 文档真没说 DomainId=5），但新流程让用户能在 tmp Excel 阶段一眼发现，先用着；③ 旧 hot-fix v3 的 NOTES 段落（`_maybe_emit_domain_pick` 的设计描述）已失效，但保留作历史参考——没移到 §"已失效"是因为 part 2 reference 它的反例价值。

    - **【.pyc cache 陷阱（2026-05-11 v4 第一次跑就踩到）】**：part 2 重构上线后用户报"还是没问我冲突"——经诊断，根因是 **`.pyc` 文件 mtime 比源文件新，python 跳过重编译**：源文件 `cantsyn_llm_extractor.py = 15:59:26`，`.pyc = 16:08:09`。SARA subprocess 跑 timesync_extract.py 时 import 缓存的是 v3 hot-fix 字节码，所以行为符合 hot-fix v3（baseline → 立刻 domain，不需要 LLM = 8 秒搞定）而不是 part 2 的"baseline → LLM → conflict → domain"。
      - **为什么源文件 mtime 比修改时间更早**：StrReplace 工具（或 Cursor 的 file write 路径）写完不刷新 mtime，导致 part 2 改动**写进了文件内容但 mtime 留在 part 1 时间戳**。Python 的字节码缓存策略是 **mtime 比较**——只要 .pyc 文件 mtime > 源文件 mtime，就直接用 .pyc，不重新解析源。修了 part 2 改动**没真正激活**直到我手动 `touch` 源文件 + 删 `__pycache__`。
      - **诊断信号链**：
        1. 用户报"还是没问我冲突"
        2. log.txt: baseline resume `17:30:38 → 17:30:46` 才 8 秒 — LLM 跑 2 个文件至少 30s，所以**LLM 没跑**
        3. tmp dir: 只有 `timesync_baseline_*` 残留，没有 v4 应该创建的 `timesync_<sid>/` 目录
        4. .pyc 时间戳全是 16:08（part 1 后），源文件时间戳 16:06 / 15:59 / 15:56（**比 part 2 改动时间早**）
        5. 源文件 grep `_route_after_merge` → 存在（part 2 改动确实写进文件了）
        6. 结论：源文件内容是 v4，但 .pyc 锁在 part 1 字节码，python 不重编
      - **修法（一次性）**：`(Get-Item $src).LastWriteTime = Get-Date` 强制刷新源 mtime + `Remove-Item __pycache__ -Recurse -Force` 删除所有缓存目录。下次 subprocess 启动时 fresh import + recompile。
      - **教训沉淀（给未来 Cursor 会话）**：**用 StrReplace / Edit 工具大改 .py 之后，必须验证文件 mtime 真的更新了**。如果用户报"行为没变化"但代码 grep 显示改了，第一反应应该是查 mtime + .pyc 而不是怀疑代码逻辑。预防性步骤：
        - 大改后跑 `Get-Item <src>.py | Select LastWriteTime` 确认 mtime 是当下；如果不是，手动 touch
        - 删除整个 `__pycache__` 是 nuclear option 但最稳妥
        - 这条**只影响 subprocess-based skill scripts**（timesync / dbc / nvm / cannm 等都是 subprocess.Popen），SARA 主进程的 import 缓存不受这个 pattern 影响（因为主进程长期 running，`importlib` 不会无故 reload）
      - **未追根究底**：StrReplace 不刷 mtime 的根因没诊断，可能是工具实现细节 / Windows 文件系统行为 / Cursor IDE 沙箱行为。下次再发现可加 issue 给 Cursor 团队。

    - **【part 3 — 每份需求文档输出独立 JSON 到项目 Output dir（2026-05-11 v5）】**：part 2 重构 + .pyc cache 修复后，用户实际跑了一轮——LLM 真的跑了，但**没弹冲突气泡**。用户说"先这样吧，多份需求文档提取结果输出多个 json 文件"——意思是冲突识别这事先不死磕，给他**raw 数据让他人工审计**。现在 per-file 临时 Excel 是 cleanup_session 时被删的（在 `%TEMP%/timesync_<sid>/` 下），用户根本没机会打开看。
      - **决策**：写**永久** per-file JSON 到**项目 Output 目录**（`<project>/Output/cubas_timesync_workflow/`），跟最终合并 Excel **同位置 + 同 timestamp 前缀**。文件名约定：
        ```
        ZEEKR_CC1E_CanTSyn_<ts>.xlsx                    ← 最终合并 Excel
        ZEEKR_CC1E_CanTSyn_<ts>_req1_zeekr.json         ← PDF 原始提取
        ZEEKR_CC1E_CanTSyn_<ts>_req2_超声波.json         ← Word 原始提取
        ```
        共享 `<ts>` 让用户视觉立刻关联是同一次 extract 的产物；req<i> 编号跟 `--input` 的逗号顺序一致。
      - **JSON schema**：每份 5 个顶级字段——
        - `module`: "cantsyn"
        - `source_file`: 干净的文件绝对路径（**不含** `[pages]` 后缀）
        - `page_range`: `"470-500"` 字符串 OR `null`（DOCX 通常是 null）
        - `extracted_at`: 共享 timestamp `YYYYmmdd_HHMMSS`
        - `extraction`: LLM extract 的**原始** dict（`{global, time_domains, requirements, _validation_warnings?}`）— 没经过 merge / 没 last-wins / 没冲突解决，是单文件视角的 ground truth。
      - **关键代码改动**（`cantsyn_llm_extractor.py`）：
        - `extract_params_from_files` 顶部预算 `timestamp` 一次（替代之前在 `_persist_excel` 内部即兴算）
        - 新加 `_write_per_file_jsons(per_file_dicts, input_files, output_path, timestamp) -> list[Path]` helper（紧跟 `_write_per_file_excels`）：解析 `[pages]` 后缀 + sanitise stem (≤ 80 chars + 去路径符) + 写 JSON
        - `extract_params_from_files` 调 `_write_per_file_jsons` 紧跟 LLM extract 之后，per_file_jsons 列表 carry 到 conflict_state / pipeline_state / `_route_after_merge` / `finalize_with_domains`
        - `_persist_excel` 加 `timestamp: str | None = None` 参数；callers 传入 pre-computed timestamp
        - `finalize_with_domains` 把 `_per_file_jsons` 加进 success result（让 assistant 在汇报时能引用 JSON 路径）
        - `_route_after_merge` 的 needs_domain_pick payload 也加 `per_file_jsons` 字段（前端 DomainPicker 将来可以加"打开第 i 份审计 JSON"按钮）
      - **删掉的**：part 2 hot-fix 里的 `_debug_per_file_dicts.json`（单文件 + 在 tmp dir + cleanup 时删）—— 被 per-file JSON 完全取代。
      - **不影响 cleanup**：per-file JSONs 在 `<project>/Output/cubas_timesync_workflow/`，**不**在 tmp dir，所以 `cleanup_session(sid)` 删 tmp dir 时不碰它们。这正是"持久审计"的核心。
      - **MVP 范围**：只 CanTSyn。StbM 同样需要这个能力，留给 part 4 扩展（同一对模式，把 `_write_per_file_jsons` 抽到 `TimeSync._extract_audit.py` 共享）。
      - **smoke 验证（5 个场景全过 2026-05-11 19:25）**：
        - [1] 两文件 extract → 写 2 个 JSON 到 project Output，每个含 5 个 schema 字段
        - [2] page_range 从 `[N-M]` 正确提取，source_file 是干净路径（无 `[pages]`）；DOCX 无 pages → page_range=null
        - [3] 同一 timestamp 关联 per-file JSONs + 最终 Excel（视觉分组）
        - [4] cleanup_session 不删 JSONs（持久化）+ finalize result 含 `_per_file_jsons` 列表
        - [5] 长文件名安全截断（≤80 chars stem，不破文件系统）
      - **遗留 / 待办**：① StbM 同样需要扩；② 前端 DomainPicker / ConflictPicker 可以加"打开第 i 份审计 JSON"链接（payload 已含 `per_file_jsons`）；③ 当前 JSON 文件名用 `req<i>_<stem>` 跟 tmp Excel 一致，但 `<i>` 是 1-based 的输入顺序，跟 `_conflict.detect_conflicts` 返回的 `file_idx` (0-based) 差一——前端展示时如果同时引用两边要注意 off-by-one；④ JSON 是写一次性永久文件，没有 versioning——同一时间秒同一项目重跑会**覆盖**（因为 timestamp 一样），实际不太会发生，但要小心；⑤ Word 漏读 bug 现在用户能直接看 `req2_*.json` 验证（如果 extraction 字段是 `{"global":{}, "time_domains":{}, "requirements":[]}` 全空 → 就是 LLM 没读到，根因是 doc parse / prompt 而不是 conflict 逻辑）。

    - **【part 4 — Markdown 表格规范化 + 参数名 fuzzy 匹配（2026-05-11 v6）】**：part 3 上线后用户实测——`req2_<word>.json` 里 `extraction` 完全空（`global.CanTSynGeneral = {}`, `time_domains.default.* = {}`, `requirements = []`）。直接 probe DOCX 解析结果 1631 字节内容完整，LLM 看了文档但没识别参数。根因诊断（3 层叠加问题）：
      1. **Word 文档用 Markdown 表格呈现参数**（python-docx 把 Word 表格转成 ` | param | unit | desc | value | `）；LLM 在英文叙事 prompt 训练下不擅长识别"值在第 4 列"。
      2. **参数名被 Word 单元格自动折行打断**：`CanTSynGlobalTimeFollowUp Timeout`（中间空格）/ `StbMTimeLeapFutureThreshol d`（换行符变空格）/ `CanTSynGlobalTimeSequence CounterJumpWidth` —— LLM 跟 schema 严格匹配时全 reject。
      3. **文档原文 typo**：`CanTSynGlobalTimeDomain**ld**`（小写 L 不是大写 I）—— 即使去空格后还是不匹配 schema 里的 `CanTSynGlobalTimeDomainId`。
      4. 既有 `extract_params_regex_fallback` 兜底也救不了：它只匹配英文叙事 pattern（"X is set to Y"），不识别 Markdown 表格行。

      **设计取舍**：用户提了一个关键泛化问题——"如果这个文档匹配了我再换个其他类型文档它还能识别吗？"。最初草稿是 hardcode typo 表（`Domainld → DomainId`）但**只对这一份文档 work**——换成另一个 OEM 不同 typo 就废。改为通用的"fuzzy match" 设计：用 difflib.get_close_matches + 阈值 0.85 + 歧义守卫（best-second 必须 ≥0.05 否则放弃猜）。这样对任何"形似 schema 名但被破坏"的 typo / fragmentation 都自适应。

      **实施（一个文件 `cantsyn_llm_extractor.py`）**：
      - **新增 `_fuzzy_match_param_name(name, candidates, threshold=0.85) -> (canonical | None, similarity)`**：分 3 步——① exact case-insensitive 直接返回 1.0；② difflib.get_close_matches 返 top-3，最佳必须 ≥ threshold；③ 第二佳如果跟最佳差距 <0.05 → 歧义放弃（cantsyn 参数名共享长前缀 `CanTSynGlobalTime…` 极易混淆，与其猜错不如放弃）。
      - **新增 `_normalise_for_extraction(doc_text) -> (text, warnings)`**：扫每行匹配 `^\s*\|.+\|\s*$` markdown 表格 → split 成 cells → 抽 cell-0 作 raw_name，last-non-empty cell 作 raw_value → skip header rows / separator / overlong descriptions（>80 chars 几乎肯定不是值是描述）→ `re.sub(r"\s+", "", raw_name)` 折行去空格 → fuzzy 匹配 schema → 命中则 append `<canonical> = <value>` 到 doc_text 末尾（**追加，不替换**——保留表格上下文给 LLM，同时给 regex fallback 提供清晰的 sentence form）→ 非 1.0 命中累积 warning。
      - **`_extract_pipeline` 调用时机**：在 `parse_document` 之后、`build_chunk_prompts` 之前一次性 normalise；regex fallback 也吃同一份 normalised text（自然受益，无须额外改）。
      - **warnings 累积**：`combined_warnings = table_warnings + validation_errors`，统一塞 `_validation_warnings`，最终在 Excel "Validation" sheet 一并展示，给用户审计 fuzzy 命中是否对（如 "Fuzzy-matched 'Domainld' → 'DomainId' (similarity 0.96)"）。

      **泛化效果**（文档类型矩阵）：
      | 输入 | Level 1（表格识别） | Level 2（fuzzy 名字） | 兜底 |
      |---|---|---|---|
      | Word 表格（用户的 ZEEKR）| ✓ | ✓ Domainld→DomainId | LLM |
      | Word 英文叙事 | n/a | n/a | regex sentence ✓（无回归） |
      | PDF 表格 | ✓ pdfplumber→md | ✓ 任何 typo | LLM |
      | TXT/MD `key=value` 列表 | n/a | n/a | regex sentence ✓ |
      | EML 邮件正文 | n/a | n/a | regex sentence ✓ |
      | 别 OEM Word（不同 typo） | ✓ | ✓ fuzzy 自适应 | LLM |

      **smoke 验证（7 个场景全过 2026-05-11 20:25）**：
      - [1] `_fuzzy_match_param_name`：exact / case-insensitive / typo `Domainld→DomainId` (sim=0.96) / 折行 collapsed-space / StbM 名字（不在 CanTSyn schema）→ None / garbage → None / empty → None
      - [2] 用户的真实 Word 文档：normalise 后 append 5 行 sentence form，包含 `DomainId=5 / FollowUpTimeout=0.25 / TxPeriod=0.5 / RxCrcValidated=YES / SequenceCounterJumpWidth=6`，1 个 fuzzy warning
      - [3] regex fallback 在 normalised text 上提到 5 个参数（之前是 0 个）
      - [4] **regression**：sample PDF 英文叙事 normalise 时不动，regex fallback 仍提 3 个参数
      - [5] header rows / separator rows 正确 skip
      - [6] 长 value cell（>80 chars）跳过（避免把 description 当 value）
      - [7] 重复 `(param, value)` pair 自动去重

      **关键体面失败**：`CanTSynRxCrcValidated = YES` 提取出来了，但 `YES` 不是合法 enum (`CRC_VALIDATED / CRC_NOT_VALIDATED / CRC_IGNORED / CRC_OPTIONAL`)。schema 校验会标 warning。这是文档跟 AUTOSAR enum 用语不一致，不是我们的责任——extraction 已经成功，校验告诉用户哪条要人工修。

      **遗留 / 待办**：① StbM extractor 同样需要这个 normalise（StbM 文档同样可能有 Markdown 表格 + typo）；② fuzzy 阈值 0.85 是手调的，未来可加 CLI flag `--fuzzy-threshold` 让用户在严格 / 宽松之间选；③ HEADER_TOKENS 集合是手列的，遇到新 OEM 文档可能要扩（比如 "Recommended" "Reference"）；④ 当前只支持 Markdown 表格，HTML 表格 / Excel 表格 / RST 表格不识别——如果将来需要再扩 pattern；⑤ value cell ≤ 80 chars 是经验值，遇到长枚举可能误杀，到时再调。

    - **【part 5 — 冲突解决 batch 化（2026-05-12 v7）】**：part 4 上线后用户实际跑一次有 N 个冲突的 extract，反馈"点完一个加载半天又弹下一个"。痛点：每个冲突一个气泡 → 每个气泡一次 LLM round-trip（Bosch MSP gateway ~15s）→ 5 冲突就是 75s 纯等待，体验"打地鼠"。
      - **决策**：把 #25 的"逐个气泡"改成"一次气泡列出 N 个冲突 + 用户全选完一次提交"。默认每个冲突勾选**最后一份文档的值**（last-wins 一致），用户什么都不改 = 旧 last-wins 行为；想 override 才动手点。
      - **wire 协议**：
        - 旧：`[CONFLICT_RESOLVE sid=x pick=<int>]` + `--resolution-id <sid> --pick <int>`（一次一个冲突）
        - 新：`[CONFLICT_RESOLVE_ALL sid=x picks="<csv>"]` + `--resolution-id <sid> --picks "<csv>"`（一次全部）
        - csv 元素 `0/1/.../-1`，`-1` = 跳过该冲突 / 缺漏 token = 等价 `-1`（防 LLM 拼错）
        - 旧协议**保留作 fallback**（脚本仍接受 `--pick` 单步），让 stale 前端 graceful degrade
      - **关键代码改动**：
        - **`_conflict.py`** 新增 `build_bulk_prompt(conflicts, source_files, tmp_files, per_file_jsons)` / `build_bulk_choices(conflicts, source_files)` / `parse_bulk_picks(picks_csv, expected_count)` 三个 helper。`build_bulk_choices` 返回 `[{conflict_idx, scope, options[{pick, label}], default_pick}]`；`default_pick` = 最后一个 candidate 的 `file_idx`（last-wins）。`parse_bulk_picks` 防御性：缺 token / 多 token / 非数字 token 都不 raise，只 log warning。
        - **`cantsyn_llm_extractor.py`**：
          - `extract_params_from_files` 现在 emit 的 `_conflict_payload` 同时包含**新 bulk 字段**（`conflicts` / `tmp_files` / `per_file_jsons`）和**旧 single-step 字段**（`choices` / `progress`）— 双 schema 共存让旧前端不破。
          - 新加 `apply_all_picks_and_finalize(sid, picks_csv) -> dict`：一次性 parse → 写 resolved → 调 `finalize_extraction(sid)`（已有，会自动走 `_route_after_merge` → 触发 domain pick 或写 final Excel）。
        - **`timesync_extract.py`**：
          - 新 CLI flag `--picks <csv>` + 7 个 alias（`--all-picks`/`--pick-all`/`--bulk-picks`/`--resolutions` 等）
          - `main()` `--resolution-id` continuation：`if args.picks is not None → _handle_bulk_continuation`，否则 fallback `args.pick → _handle_continuation`
          - 新 `_handle_bulk_continuation(sid, picks_csv)`：peek state.module → CanTSyn 调 `apply_all_picks_and_finalize`；StbM 还没 bulk 版本则 silently degrade（取 csv 第一个 token 调旧 `_handle_continuation`，并 log warning）
          - `_emit_needs_conflict_resolution` 同时 emit `conflicts`（bulk）+ `choices`（legacy）让前端选用
        - **`web/static/js/components/ChatPanel.js`**：
          - 新 `BulkConflictPicker` 组件：N 个冲突 N 组单选 radio + max-h:400px 滚动 + "全部用 fileN" 快捷行（动态从 conflicts 求 file_idx 并集渲染）+ "全部跳过" + "一键确定"
          - `tool_result` handler 加 routing：`if conflict.conflicts && length > 0 → role:"bulk-conflict"` 用新组件；否则 fallback ConfirmGenerate 单步模式
          - render dispatch 加 `m.role === "bulk-conflict"` 分支；onConfirm 发 `[CONFLICT_RESOLVE_ALL sid=x picks="<csv>"]`，onSkipAll 发全 -1 csv
          - **零负面影响**：旧 `role: "confirm"` 路径完全不动；StbM 流程（不发 `conflicts` 字段）自动走旧路径
      - **UX 设计要点**：
        - 默认 = last-wins 不要求用户全部点一遍 → 用户什么都不改 = 等价旧默认 = 不破老用户习惯
        - 快捷行 "全部用 file0" / "全部用 file1"：典型场景"我相信这一份文档，全用它的"
        - 滚动设计：max-h:400px + overflow-y-auto，N=20+ 冲突也不撑爆气泡
        - 跳过单个：每个冲突 radio list 末尾有 "跳过 (用 last-wins)" 选项
      - **smoke 验证（5 场景全过 2026-05-12 09:55）**：
        - [1] `parse_bulk_picks("0,1,-1,1", 4)` → `{"0":0,"1":1,"2":-1,"3":1}` ✓
        - [2] `parse_bulk_picks("", 3)` → 全 -1（防呆 sentinel） ✓
        - [3] `parse_bulk_picks("0,abc,2", 3)` → `{"0":0,"1":-1,"2":2}` + warning（非数字 token 安全降级） ✓
        - [4] `parse_bulk_picks("0,1", 4)` → `{"0":0,"1":1,"2":-1,"3":-1}`（缺漏默认 -1） ✓
        - [5] `apply_all_picks_and_finalize` 端到端：3 个冲突 → 全选 file 1 → merged 包含 file 1 的值 → 自动进 needs_domain_pick ✓
        - regression: 旧 `--pick` 单步路径仍 work（`_handle_continuation` 没碰）
      - **遗留 / 待办**：① StbM 也要 bulk 化（当前 silent degrade 取 csv 第一个 token 调旧 single-step，能 work 但 UX 不对等）；② BulkConflictPicker UI：冲突 N=50+ 时滚动会很长，可考虑加按 (kind, container) 分组折叠；③ 默认 last-wins 是隐式的 — 用户可能没意识到"我没改任何东西就提交了 = 全用最后一份文档"，UI 顶部应加更醒目提示；④ `--picks` CSV 长度不匹配 conflicts 数量时只 log warning 不报错，理论上可能让用户误以为"我只填了 3 个 token，所以只有 3 个冲突被解决"——但其实第 4+ 个走默认 -1。要不要改成强制 mismatch raise？现在选 forgiving，等用户反馈再调；⑤ 旧单步协议保留是为了 graceful degrade — 等所有用户都用新前端后可清理（设个删除 deadline，比如 2026-08）。

    - **【hot-fix v7 — finalize_with_domains 返回 raw merged 让大段文字回归（2026-05-12 13:30）】**：part 5 上线后用户跑成功并截图——chat 里又看到一坨完整 envelope JSON dump，含 `global / time_domains / default / CanTSynGeneral / CanTSynGlobalTimeMaster / ...` 等 raw merged dict 全部嵌套字段 + `_validation_warnings` array。**这是 #27 part 4 修过一次的同名 bug 的回归**。
      - **根因**：part 5 改造 `finalize_with_domains` 时直接在 raw merged dict 上加 `_action / _excel_path / _per_file_jsons` 然后 return：
        ```python
        merged["_action"] = "success"
        merged["_excel_path"] = str(excel_path)
        return merged
        ```
        让 result 携带整个 LLM extraction tree。`_finalize_extract_envelope` 的 strip 列表只 drop `global_params / timedomain_params / requirements / warnings / input_files_count / applied`（**summary integer 字段**），但 raw merged 里的字段名是 `global / time_domains / requirements`（**dict / list buckets**）—— **strip 列表跟实际字段名不匹配**！所以 strip 失效，整个 merged 树进 envelope 顶级 → ToolOutput.data → progress_reporter 的 ```json fence → 大段文字。
      - **#27 part 4 当初的修法**：让 `_extract_pipeline` 写 stderr 而不是 stdout，避免 print 残留进 envelope。但当时 `finalize_with_domains` 还没诞生（#28 part 5 才加），所以那次修复没覆盖到这条 return-merged 的新分支。**新加 finalize 路径 = 新潜在的"大段文字"源**，下次再加 finalize 类函数要主动 review envelope shape。
      - **修法（双管齐下）**：
        - **`finalize_with_domains` 返回 SLIM dict**（不再 mutate-then-return raw merged）：从 merged 算 summary integers（`global_params / timedomain_params / requirements 计数 / warnings 计数 / input_files_count`）+ 加 framework 必需字段（`module / output_dir / output_files / params_excel / applied`）+ 下划线 metadata（`_action / _excel_path / _per_file_jsons / _validation_warnings`）。Shape 跟 `_finalise_result`（`_run_cantsyn` 的 result wrapper）完全一致，让 `_finalize_extract_envelope` 的 strip 列表能匹配上。
        - **`_finalize_extract_envelope` 把 `_validation_warnings` 折进 message**（前 3 条逐字 + tail 计数 "...还有 N 个"）+ 加防御性 strip 列表（`global / time_domains / time_bases` raw merged bucket names），这样即使将来又有 caller 漏 slim 也兜得住。
      - **smoke 验证（3 场景全过 2026-05-12 13:28）**：
        - [1] `finalize_with_domains` 返回 14 个字段（vs 旧版 raw merged 50+ 嵌套），`requirements` 是 integer count 不是 list，summary integers 全对
        - [2] `_finalize_extract_envelope` 把 `_validation_warnings` 折进 message（含头 3 条 + tail），strip 后剩 7 个 critical 字段
        - [3] conflict path（`apply_all_picks_and_finalize` → `finalize_extraction` → `_route_after_merge` → `finalize_with_domains`）也走 slim shape
      - **教训沉淀（写进 §2 设计原则补丁）**：**任何返回给 CLI 顶层并最终 emit_envelope 的 dict 都不能含 raw extraction state**（merged dict 树、conflict_state、domain_state、文件路径列表等）。**新加 finalize 类函数前要先看一眼 `_finalise_result` 的 slim shape，照着做**。已经在 `_finalize_extract_envelope` 加了防御性 strip raw merged bucket name —— 下次再有人漏 slim 至少 chat bubble 不会爆。
      - **遗留 / 待办**：① StbM 端 finalize 路径暂没 `finalize_with_domains` 等价物（StbM 没 part 1 domain pick），目前 `_run_stbm` 走 `_finalise_result` 路径天然 slim，无问题；但 StbM 后面如果加 part 1 同样气泡，要复制 slim envelope shape；② `_validation_warnings` 头 3 条 + tail 计数是经验值，N=20+ warnings 可能仍然冗长，到时再调成"折叠"或"摘要表"。

    - **【hot-fix v8 — user message 协议头精简（2026-05-12 13:48）】**：v7 把 chat assistant 输出的 envelope 缩小后，用户截图新一轮跑通的对话，发现**user 自己发出去的消息**还是又长又冗（大概 80~150 字一行），全是"请用 timesync_extract.py --xxx-id=... --xxx=... 继续提取流程（不要传 --module / --input / --baseline-arxml，脚本会从会话状态读回所有参数）。"这种重复废话。视觉很挤，跟前后的 assistant 卡片混在一起难辨主次。
      - **决策**：所有从前端 picker 发出去的 user message 都砍到**单行 = 协议头 + 命令模板**，不再带任何中文叙述。SKILL.md §3.x 各节里已经把"看到 [XXX] 立即调 ...py --xxx" 写成最高优先级硬规则，user message 不需要再重复。
      - **协议头 → 单行命令模板对照**（5 个 picker，全部精简）：
        | bubble | 旧（v7 verbose） | 新（v8 单行） |
        |---|---|---|
        | FileSelector | "已选好需求文件，请继续执行 timesync_extract.py 提取参数。input: A,B。第二次 tool_call **只允许** 传 `--module` 和 `--input` 两个 flag，其它 flag（尤其 --baseline-arxml / --no-baseline / --apply-arxml）一律不要传——脚本会自动弹 baseline 选择气泡，由用户从候选 ARXML 里挑一份。" | `[INPUT_FILES] timesync_extract.py --input "A,B"` |
        | Baseline pick | `[BASELINE_PICK sid=x pick=N] 请用 timesync_extract.py --baseline-pick-id=x --baseline-pick=N 继续提取流程（不要传 --module / --input / --baseline-arxml，脚本会从会话状态读回所有参数）。` | `[BASELINE_PICK sid=x pick=N] timesync_extract.py --baseline-pick-id=x --baseline-pick=N` |
        | Conflict bulk (确定) | `[CONFLICT_RESOLVE_ALL sid=x picks="..."] 请用 timesync_extract.py --resolution-id=x --picks="..." 继续提取流程（不要传 --module / --input / --baseline-arxml，脚本会从会话状态读回所有参数）。` | `[CONFLICT_RESOLVE_ALL sid=x picks="..."] timesync_extract.py --resolution-id=x --picks="..."` |
        | Conflict bulk (跳过) | 同上但 picks="-1,-1,..." + "用户选择全部跳过，所有冲突走 last-wins" | 同上模板，picks="-1,-1,..." 不带尾巴 |
        | Conflict legacy single | `[CONFLICT_RESOLVE sid=x pick=N] 请用 timesync_extract.py --resolution-id=x --pick=N 继续提取流程。` | `[CONFLICT_RESOLVE sid=x pick=N] timesync_extract.py --resolution-id=x --pick=N` |
        | Domain pick (确定) | `[DOMAIN_PICK sid=x pick="..."] 请用 timesync_extract.py --domain-pick-id=x --domain-pick="..." 继续提取流程（不要传 --module / --input / --baseline-arxml，脚本会从会话状态读回所有参数）。` | `[DOMAIN_PICK sid=x pick="..."] timesync_extract.py --domain-pick-id=x --domain-pick="..."` |
        | Domain pick (跳过) | 同上但 pick="" + "用户选择跳过 domain 映射，default 参数将由 apply 阶段广播。" | 同上模板，pick="" 不带尾巴 |
        | Variant pick (codegen) | "已选好 variant：X。请继续执行 timesync_codegen.py 生成代码（首次配置时记得带 --save 一次性持久化 PVER + variant）。" | `[VARIANT_PICK] timesync_codegen.py --variant=X --save` |
      - **同步改动**：
        - **`web/static/js/components/ChatPanel.js`** 改 6 处 onConfirm / onSkip：FileSelector / variant / Baseline / Conflict bulk + skip / Domain + skip / Conflict legacy single
        - **`SKILL.md`** §1 / §3.1 / §3.2 / §3.3 各处协议头示例从 verbose 中文改成单行命令模板，跟实际 user message 一致（不一致会让 LLM 误解："SKILL.md 例子比真实消息长得多，是不是哪里漏了？"）
      - **关键设计决策（为什么不只发协议头）**：理论上 `[BASELINE_PICK sid=x pick=0]` 单独就够了 —— SKILL.md 硬规则告诉 LLM 该调 `timesync_extract.py --baseline-pick-id <sid> --baseline-pick <N>`。但实际部署 LLM 经常**忘记 SKILL.md 细节**（cache 失效 / 上下文太长被挤出），单独协议头容易让 LLM 重新猜 flag 名（"是 --baseline-pick-id 还是 --baseline-id？"）。**带上完整命令模板可以让 LLM 直接 cargo-cult 复制**，不需要任何 reasoning。这是 ROI 最高的一行 boilerplate —— 长度只增加 ~50 字符但消除了 LLM 重组 flag 时的失败模式。
      - **不带"请用 ... 继续提取流程（不要传...）"中文废话的理由**：
        1. SKILL.md 硬规则已经写了 "看到 [XXX_TYPE] 立即发 tool_call ...py --xxx-id=<sid> --xxx=<N>"，不需要在 user message 里重复
        2. "不要传 --module / --input" 这些禁令是给 LLM 看的，而 LLM 已经从命令模板里看到"只列了这 2 个 flag"——隐式信号比显式禁令更稳（LLM 不会去猜"那是不是要加额外 flag"，看到模板就用模板）
        3. 用户视角：80~150 字 vs 50 字，差 2-3 倍视觉占用；user 不读代码不需要中文解释
      - **regression 担保**：这是纯 user-message 文本变化，**不涉及 backend / SKILL.md 硬规则逻辑改动**。只要 LLM 仍然按 SKILL.md 硬规则识别协议头（`[BASELINE_PICK ...]` / `[CONFLICT_RESOLVE_ALL ...]` / `[DOMAIN_PICK ...]` 等开头），就跟以前一样工作。SKILL.md 同步更新让示例跟现实对齐。
      - **遗留 / 待办**：① 如果 LLM 不严格按 SKILL.md 硬规则（比如新加的 LLM 模型 cache 失效），新精简版可能让 LLM 重组 flag 时出错；这种情况需要回滚 verbose 模式，所以**保留旧 verbose 文案在 git 历史**作 fallback 模板，需要时一键还原；② `[INPUT_FILES]` 协议头是新发明的，跟现有 `[BASELINE_PICK]` / `[CONFLICT_RESOLVE_ALL]` / `[DOMAIN_PICK]` 系列对齐风格；将来 codegen 也加 picker 时同样要起个协议头（`[VARIANT_PICK]` 等）。

    - **【hot-fix v9 — user message 协议头去掉、改自然语言双行结构（2026-05-12 14:45）】**：v8 上线后用户截图新一轮跑通对话，看到 `[INPUT_FILES] timesync_extract.py --input "..."` 这样的单行 message 仍然觉得"还是一大堆机器语言"。原话："写成人能理解的自然语言"。
      - **决策**：把 v8 的 `[XXX_TYPE sid=x ...]` 协议头**全部删掉**，改成两行结构：
        - **首行**：人话 emoji 摘要（`📄 我选好需求文件:` / `✅ baseline 选好` / `✅ N 个冲突已选好` / `⏭️ 全部冲突跳过` 等），告诉用户**做了什么决策**
        - **末行**：完整命令模板（`timesync_extract.py --xxx-id=x --xxx="..."`），让 LLM cargo-cult
      - **协议头识别 → flag 名识别**：v8 SKILL.md 硬规则用 `[XXX_TYPE]` 协议头作识别 trigger，v9 改用 flag 名（每个 flag 都唯一对应一种气泡）：
        - `--baseline-pick-id` → baseline pick reply（§3.2）
        - `--resolution-id` + `--picks` → bulk conflict resolution reply（§3.1）
        - `--resolution-id` + `--pick`（单数）→ legacy single-step conflict reply
        - `--domain-pick-id` → domain pick reply（§3.3）
        - 含 `--input` 但无以上 id flag → FileSelector reply（§1）
        每个 flag 名都跟脚本 argparse 对应唯一气泡，识别比 protocol header 同样可靠（且 SKILL.md 例子跟 user message 视觉一致，LLM 不会困惑）。
      - **8 处 user message 改造**（`web/static/js/components/ChatPanel.js`）：
        | bubble | v8 (一行机器代码) | v9 (两行人话+命令) |
        |---|---|---|
        | FileSelector | `[INPUT_FILES] timesync_extract.py --input "A,B"` | `📄 我选好需求文件:\n  - A\n  - B\ntimesync_extract.py --input "A,B"` |
        | Baseline pick | `[BASELINE_PICK sid=x pick=N] timesync_extract.py --baseline-pick-id=x --baseline-pick=N` | `✅ baseline 选好：候选 N\ntimesync_extract.py --baseline-pick-id=x --baseline-pick=N` |
        | Bulk conflict (确定) | `[CONFLICT_RESOLVE_ALL sid=x picks="..."] timesync_extract.py --resolution-id=x --picks="..."` | `✅ N 个冲突已选好\ntimesync_extract.py --resolution-id=x --picks="..."` |
        | Bulk conflict (跳过) | 同上 picks="-1,..." | `⏭️ 全部冲突跳过（用 last-wins 默认值）\ntimesync_extract.py --resolution-id=x --picks="-1,-1,..."` |
        | Conflict legacy single | `[CONFLICT_RESOLVE sid=x pick=N] timesync_extract.py --resolution-id=x --pick=N` | `✅ 冲突已选：候选 N\ntimesync_extract.py --resolution-id=x --pick=N` |
        | Domain (具体名) | `[DOMAIN_PICK sid=x pick="..."] ...` | `✅ TimeDomain 选好：name1, name2\ntimesync_extract.py --domain-pick-id=x --domain-pick="name1,name2"` |
        | Domain (全选) | `[DOMAIN_PICK sid=x pick="*"] ...` | `✅ TimeDomain 全选（应用 default 到所有候选）\ntimesync_extract.py --domain-pick-id=x --domain-pick="*"` |
        | Domain (跳过) | `[DOMAIN_PICK sid=x pick=""] ...` | `⏭️ 跳过 domain 映射（default 参数留给 apply 阶段广播）\ntimesync_extract.py --domain-pick-id=x --domain-pick=""` |
        | Variant pick (codegen) | `[VARIANT_PICK] timesync_codegen.py --variant=X --save` | `✅ variant 选好：X\ntimesync_codegen.py --variant=X --save` |
      - **同步改 `SKILL.md`**：§1 / §3.1 / §3.2 / §3.3 各处协议头示例改自然语言双行版；硬规则识别条件从 `[XXX_TYPE sid=...]` 改为"看 user message 首行 emoji 摘要 + 末行 flag 名"。
      - **设计决策（为什么不全删命令行）**：理论上只留首行人话，让 LLM 看 SKILL.md 硬规则去**重组**命令也行。但实测 LLM 经常忘记 flag 名细节（特别是 `--baseline-pick-id` 还是 `--baseline-id`），重组失败率不低。**保留命令模板末行 = 让 LLM 直接复制**，0 reasoning 风险。多 60 字符换 100% 命中率。
      - **设计决策（emoji 是否合适）**：助理 chat 里加 emoji 一般要慎用（system prompt "Only use emojis if the user explicitly requests it"）。但**这里是 user message**，不是 assistant message —— 是从前端 picker 自动构造的，给用户**自己**看的状态摘要。emoji 在这里增强可读性（一眼看出"做了什么决策" vs "跳过了什么"），算"用户视角的状态标记"。如果用户反馈 emoji 也不喜欢可以拿掉。
      - **regression 担保**：纯前端 user-message 文本变化 + SKILL.md 硬规则识别条件变化，**后端 backend / argparse / continuation handler 完全没碰**。新 user message 末行的命令跟旧 user message 末行的命令**字符级相同**（都是 `timesync_extract.py --xxx-id=x --xxx="..."`），LLM 即使误解首行人话只要 cargo-cult 末行就能正常工作。
      - **遗留 / 待办**：① 自然语言摘要是中文，对国际化场景（英文用户）不友好 — 后续可加 i18n；② 双行结构在 chat 里仍占 2 行屏幕空间，比单行长但比原 v7 verbose 短；③ SKILL.md 硬规则现在依赖"flag 名唯一识别"假设，将来加新气泡时也要保证 flag 名独特性（不能两种气泡共用 `--xxx-id` 命名）。

    - **【part 6 — role-aware default expansion（2026-05-12 v10 / 15:35）】**：v9 上线后用户跑成功并截图最终 Excel — 发现一个 AUTOSAR 合规性 bug：`CanTSynGlobalTimeDomain_RFC` 同时显示了 `CanTSynGlobalTimeMaster.{TxCrcSecured,TxPeriod,...}` 和 `CanTSynGlobalTimeSlave.{FollowUpTimeout,SequenceCounterJumpWidth,RxCrcValidated}` 两个角色的参数行（5 个 NEW 标签）。**AUTOSAR ECUC 规则**：一个 `CanTSynGlobalTimeDomain` 容器要么挂 `CanTSynGlobalTimeMaster` sub-container 要么挂 `CanTSynGlobalTimeSlave`，**不能两者并存**。
      - **根因**：`_expand_default_into_targets`（NOTES #28 part 1）把 `default` 桶里的全部参数（不分容器类型）复制到每个 target domain，包括 Master 和 Slave 容器。但实际每个 domain 只能是其中一个角色，复制全部 → Excel 里出现"违反 AUTOSAR 的混合 sub-container"行。
      - **修法（双管齐下）**：
        - **`cantsyn_arxml_writer.list_time_domains` 扩 `role` 字段**：peek 每个 baseline ARXML domain 的 SUB-CONTAINERS，找到 `CanTSynGlobalTimeMaster` shell（不管空满）→ `role="master"`；找到 `CanTSynGlobalTimeSlave` → `role="slave"`；都没有或都有 → `role=None`（前者是新 bootstrap domain，后者是 baseline 自己已经违 AUTOSAR — 都按 permissive 处理 + log warning）。
        - **`cantsyn_llm_extractor._expand_default_into_targets` 加 `domain_roles` 参数 + `_container_role_filter` helper**：展开时按 `(container_name, role)` 过滤——
          | container | role=master | role=slave | role=None |
          |---|---|---|---|
          | `CanTSynGlobalTimeMaster` / `MasterPdu` | ✓ 展开 | ✗ 跳过 | ✓ 展开 |
          | `CanTSynGlobalTimeSlave` / `SlavePdu` | ✗ 跳过 | ✓ 展开 | ✓ 展开 |
          | `CanTSynGlobalTimeDomain`（含 DomainId 等元数据） | ✓ 展开 | ✓ 展开 | ✓ 展开 |
          | 其它（`CanTSynGeneral` 等 global） | ✓ 展开 | ✓ 展开 | ✓ 展开 |
          `role=None` 走 permissive 是为了 back-compat：① `--no-baseline` 用户没有 ARXML 可以推 role；② 用户在 domain picker 手填了 baseline 没列的新 domain 名 — 让用户自己手动删 Excel 里的错位行，比丢失数据安全。
        - **`_persist_excel` 在调 `_expand_default_into_targets` 前先调 `list_time_domains(baseline_arxml)` 抽 roles**：构成 `{domain_name: role_str | None}` map 传进去。如果 `--no-baseline` / 读 ARXML 失败 → 空 map → 全 permissive → warning 提示用户 Excel 可能含两种 role 行需手动清理。
      - **关键设计：为什么"宽容失败"而不是"严格失败"**：
        1. baseline 角色信息缺失是合理场景（新项目、`--no-baseline` 用户、用户手填新 domain）—— 严格 reject 会让这些场景无法继续
        2. 错位 Excel 行是**视觉可见**的（用户在 Excel 一眼能看出 Master + Slave 都有 → 知道要删）；丢失参数则**视觉不可见**（用户看不到本该有的行被悄悄丢了，等 apply 失败才发现）
        3. 用户报告这个 bug 时已经看到 Excel 了 — 说明视觉信号有效
      - **smoke 验证（5 场景全过 2026-05-12 15:35）**：
        - [1] `list_time_domains` 在 ZEEKR template 上返回 3 个 domain 都 `role="master"`（template 的实际配置确实是 master 端）
        - [2] `_container_role_filter` 14 个 case：master/slave/None × 4 类容器 × 期望值
        - [3] 端到端：default 含 Master+Slave+Domain 容器 → 展开到 3 个 target domains（master/slave/None）→ master domain 只有 Master+Domain，slave domain 只有 Slave+Domain，None domain 兼容两者
        - [4] `domain_roles=None`（不传参）→ legacy permissive 行为不变
        - [5] 已存在 per-domain 值不被 default 覆盖（之前的 part 1 行为保留）
      - **遗留 / 待办**：① StbM 端无类似 master/slave 双角色概念（`StbMSynchronizedTimeBase` 只有 master 一种 role），part 6 不影响 StbM 流程；② 如果用户有罕见场景需要"一个 domain 配置成 Master + 另一个 Slave shell 备用"（违反 AUTOSAR 但实测某些工具允许），可以加 CLI flag `--no-role-filter` 退化为 permissive；目前没遇到，暂不做；③ 当 baseline 里**两个角色都存在**（malformed ARXML），part 6 当前的策略是 `role=None` + warning + permissive 展开，跟 baseline 保持一致 — 没强行修复 baseline 错配，因为脚本不是 ARXML linter。

29. **chat 自然语言改 Excel 参数 MVP（2026-05-12 v11 / 16:10）**：用户想在 chat 里直接说"把 Domain_RFC 的 TxPeriod 改成 0.2"修改已经生成的 Excel 参数，不用重跑 LLM extract。经过 2 组 AskQuestion 敲定 scope：
    - 场景：post-extract review（extract 完发现某参数不对，不是另起一份）
    - 交互：自然语言（LLM 解析"把 X 改成 Y" → 拼 CLI changes）
    - 保存：覆盖原 Excel + 自动备份 `.bak.<ts>.xlsx`
    - 确认：直接改 + chat 报 diff（错了靠 .bak 回滚）
    
    **新建 `skills/cubas_timesync_workflow/scripts/timesync_modify.py`**：
    - **CLI**：`--module {stbm|cantsyn}` + `--changes "<csv>"` + 可选 `--excel <path>` (auto-find) + 可选 `--no-backup`
    - **`--changes` 语法**：`;` 分隔多条；每条 1/2/3 段灵活——
      - 3 段：`Domain_RFC.CanTSynGlobalTimeMaster.CanTSynGlobalTimeTxPeriod=0.2`（精确）
      - 2 段：`CanTSynGeneral.CanTSynMainFunctionPeriod=0.005`（global 域）
      - 1 段：`CanTSynGlobalTimeTxPeriod=0.2`（fuzzy，自动找域+容器）
    - **关键 helper 5 个**：
      - `_pick_latest_excel(module)` — 复用 `timesync_apply._pick_latest_params` 逻辑找 `<project>/Output/cubas_timesync_workflow/*_<Module>_*.xlsx`，跳过 `*.bak.*` / `*_changes` 这些非主 Excel
      - `_backup(excel_path)` — `shutil.copy2` 写 `.bak.<ts>.xlsx` next to original，多次累积
      - `_parse_changes(csv_str)` — split `;` + 每条 split `=` + 路径 split `.`，1/2/3 段统一 dict shape `{raw, domain, container, param, value, _error?}`
      - `_read_parameters_sheet(excel_path)` — openpyxl 打开 + 读 Parameters sheet header → 返回 `(workbook, rows)`，每行带 `_row` (1-based) + `_col_value` / `_col_diff` / `_col_apply` 让 patcher 精确定位单元格；不读 nested sheets / Requirements / Validation（patch 法不动它们）
      - `_match_rows_for_change(rows, change)` — case-insensitive 三元组匹配（domain / container 为 None 时不约束）；返回 0 / 1 / N 命中行；N≥2 → 上层走 `needs_disambiguation` envelope
    - **`_apply_change_to_workbook(wb, row, new_value)`**：openpyxl 直接 patch Value cell + Diff='MODIFIED' + Apply='Y' 三个 cell；返回 log dict 含 `old_value/new_value/row/domain/container/param`
    - **`_build_summary_line(applied, errors)`**：输出 LLM 该 quote verbatim 的"✓ 已修改 N 项: ..."一行（多于 3 项折叠"...还有 X 项"）
    
    **设计取舍**：
    | 取舍 | 选择 | 理由 |
    |---|---|---|
    | patch vs 重写整个 Excel | **openpyxl patch 单元格** | 不动 Requirements / Validation / nested sheets，不需要重读 baseline ARXML；速度快（毫秒级）；安全（最小改动面） |
    | 改 Diff 列标记 | `MODIFIED`（不是 CHANGED） | 跟 LLM extract 时的 CHANGED / NEW 区分开，audit trail 清晰 |
    | nested sheets 怎么办 | 不动，警告"Parameters 是 source of truth" | 重新生成 nested 需要重读 baseline + merge 风险；用户能接受 |
    | 备份策略 | `<name>.bak.<ts>.xlsx` 累积 | 多次 modify 各保一份，回滚到任意一次 |
    | 歧义处理 | emit `needs_disambiguation` + 候选列表，让 LLM 让用户消歧 | 比 silently 改第一个安全；sample 输出 "参数 'TxPeriod' 在 Excel 里有 3 个匹配..." |
    | StbM | MVP 先 CanTSyn；StbM 接 `--module stbm` 但未充分测 | 跟 `_match_rows_for_change` 是 module-agnostic 的，理论 work；用户报问题再 patch |
    
    **envelope shape**：
    ```json
    {"success": true, "module": "cantsyn",
     "excel": "...xlsx", "backup": "....bak.<ts>.xlsx",
     "applied": [{"domain": "Domain_RFC", "container": "CanTSynGlobalTimeMaster",
                  "param": "CanTSynGlobalTimeTxPeriod",
                  "old_value": "0.5", "new_value": "0.2", "row": 12}, ...],
     "applied_count": 3,
     "errors": [],
     "summary_line": "✓ 已修改 3 项: Domain_RFC.TxPeriod 0.5→0.2, ..."}
    ```
    歧义场景：
    ```json
    {"success": false, "module": "cantsyn",
     "needs_disambiguation": true,
     "ambiguous": [{"change": "TxPeriod=0.2", "param": "...", "value": "0.2",
                    "candidates": [{"domain": "Domain_RFC", ...}, ...]}],
     "error": "参数 'TxPeriod' 在 Excel 里有 3 个匹配 — 请告诉我具体改哪个..."}
    ```
    
    **SKILL.md 新加 §3.4** "改提取参数（chat 自然语言）"：触发词列表 + 命令模板 + 1/2/3 段语法说明 + envelope 字段含义 + 汇报规则（用 summary_line 原文 + 列出 applied 每条）+ 关键约束（不动 ARXML / nested sheet 不同步 / 备份累积 / MVP 仅 CanTSyn）。
    
    **MVP 边界（明确不做的）**：
    - 不重写 nested per-domain sheets（需要重读 baseline + merge，复杂度大）
    - 不做 batch undo（用户自己用 .bak.<ts>.xlsx 回滚）
    - 不做 schema validation（值类型对错让用户自己看 Validation sheet）
    - 不做 dry-run mode（用户已选"直接改 + diff 报告"）
    - 不做 LLM tool call 自动触发（依赖 SKILL.md 触发词让 LLM 主动调）
    
    **smoke 验证（必须做）**：
    - 【场景 1】3 段精确改：`--changes "Domain_RFC.CanTSynGlobalTimeMaster.CanTSynGlobalTimeTxPeriod=0.2"` → applied 1 项 + .bak 写入
    - 【场景 2】2 段 global：`--changes "CanTSynGeneral.CanTSynMainFunctionPeriod=0.005"` → applied 1 项
    - 【场景 3】1 段 fuzzy 单匹配：`--changes "CanTSynMainFunctionPeriod=0.005"`（global 域唯一） → applied 1 项
    - 【场景 4】1 段 fuzzy 多匹配：`--changes "CanTSynGlobalTimeTxPeriod=0.5"`（多个 domain 都有 Master.TxPeriod） → needs_disambiguation envelope + 候选列表
    - 【场景 5】参数不存在：`--changes "UnknownParam=0.5"` → success=false + errors 列出
    - 【场景 6】多条 changes 一次：3 条 `;` 分隔 → applied 3 项 + 单一 .bak
    - 【场景 7】`--no-backup` → 不写 .bak 文件
    - 【场景 8 regression】StbM extract / apply / codegen 不变（modify 是新加路径，不影响旧脚本）
    
    **遗留 / 待办**：① ~~nested per-domain sheets 重生成~~ → **part 2 已解决**（cell-level sync）；② StbM 完整测试（schema 跟 CanTSyn 不同，可能 `_match_rows_for_change` 在某些 edge case 表现不一样）；③ 加 `--list` flag 让用户先看当前 Excel 有哪些可改参数（"我不记得参数名，列出来给我看"场景）；④ 数值校验（用户写 `TxPeriod=abc` 字符串会写进去，让 Validation sheet 报）；⑤ batch undo helper 把最新 .bak 复原到原文件；⑥ 当前 LLM 自然语言到 changes csv 的转换由 SKILL.md §3.4 引导 LLM 自己拼，没有强制 prompt template — 后续如果 LLM 经常拼错可以加 schema 列出当前可用 (TimeDomain.Container.Param) 三元组 cache 给 LLM 看。

    - **【part 2 — nested sheet sync 修复（2026-05-12 v12 / 17:00）**：part 1 的 MVP 选择"只 patch Parameters sheet"做 trade-off，导致用户在 Excel 默认打开 `1_General` 或 `<idx>_<TimeDomain>` 这种 nested 预览 sheet 时**看到 stale 旧值**。用户截图复现：`CanTSynMainFunctionPeriod` 在 Parameters 显示 0.7（已改），但 1_General 还显示 0.005（未同步）。
      - **决策**：放弃"只 patch Parameters" 的 MVP 取舍，改成 **Parameters + 对应 nested sheet 同步 patch**（cell-level，不重写整个文件）。比 plan 里讨论过的"完整重写 Excel" 方案更安全（不依赖 baseline ARXML 重读、不改 Requirements/Validation 等无关 sheet、毫秒级速度）。
      - **关键代码改动（`timesync_modify.py`）**：
        - 新加 `_INVALID_SHEET_CHARS` 常量（mirror `_save_excel` 的 sheet name 净化 regex）
        - 新加 `_is_nested_param_sheet(name)`：识别 nested sheet（前缀 `1_General` / `2_..9_`，排除 `Parameters` / `Overview` / `Requirements` / `Validation`）
        - 新加 `_find_target_nested_sheet(wb, domain)`：global → "1_General"；其他 → 找名字以 `<idx>_<sanitized_domain>` 开头的 sheet（容忍 `_save_excel` 的 31-char 截断 + 字符净化）
        - 新加 `_sync_to_nested_sheet(wb, sheet, container, param, new_value)`：在 nested sheet 里 scan 行（row 1 是 banner / row 2 是 header / row 3+ 是 data + 偶尔的 group header 行），找匹配的 (Container, Parameter) 行，patch Value + Diff (if column exists) + Apply cells；返回 True/False
        - `_apply_change_to_workbook` 改造：patch Parameters 后立刻调 `_find_target_nested_sheet` + `_sync_to_nested_sheet`；返回 dict 加 `synced_to` 字段（nested sheet name 或 None 表示没找到对应 sheet）
        - main flow 末尾的 chat 报告增加 `n_nested_unsynced` 计数：如果有 changes 没同步到 nested（比如手填了 baseline 没列的 domain 名），summary_line 末尾追加"(注意: N 项未同步到 nested 预览 sheet — 以 Parameters sheet 为准)"
      - **Container 列 indent 容忍**：nested sheet 的 Container 列有 AEEE 风格的深度缩进（前导空格）—— 用 `str(cell.value).strip()` 比较忽略缩进。
      - **Diff 列可选**：`_hierarchy_columns(has_baseline=False)` 不含 Diff 列；sync 时 `col_diff = headers.get("Diff")`，None 时跳过 Diff cell update（Apply='Y' 仍设置）。
      - **smoke 验证（5 场景全过 2026-05-12 17:07）**：
        - [1] fixture 用 `_save_excel` 真生成含 Overview / 1_General / 2_<domain> / 3_<domain> / Parameters 的 Excel
        - [2] 改 global `CanTSynMainFunctionPeriod` → Parameters + 1_General 都是新值（**直接复现并修复用户 bug**）
        - [3] 改 Domain_RFC 的参数 → 同步到 `2_CanTSynGlobalTimeDomain_RFC`，Domain_RRR 的同名参数**不被影响**（无 cross-domain spillover）
        - [4] 多 changes 一次（global + domain 混合）→ 两个 nested sheet 都同步
        - [5] Apply='Y' 在 nested sheet 也设置（Diff='MODIFIED' 仅在 has_baseline=True 时设置；smoke 用 baseline=None 所以 Diff 列不存在，验证 graceful skip）
      - **envelope 新字段** `applied[i].synced_to`：nested sheet 名（成功）或 null（domain 名匹配不到对应 sheet，比如用户 modify 了一个 baseline 没列的手填 domain）。LLM 看到 null 应在 chat 提醒用户"该参数 nested 预览未更新"。
      - **遗留 / 待办**：① Container 名字 sanitisation 边界：如果 `_save_excel` 把某 sheet name 截到 31 char（domain 名超长），`_find_target_nested_sheet` 用 `startswith` 容忍前缀截断，但用户改了截断后才独有的 suffix 会匹配不到 — 极罕见；② 如果用户多次 modify 同一参数，Diff 列**始终标 'MODIFIED'**（不显示历史链）。够用，不做 audit log；③ Diff 列在 has_baseline=False 时不存在 → 用户改了之后看不到"我改过这个" 的视觉标记，只能靠 Apply='Y' + Validation sheet warning 辨识。
    - **教训沉淀（设计原则补丁）**：跨气泡边界的 user message 必须**自带动作语义**而不只是数据。前端把"用户从气泡提交了什么"打包成 user message 时，光有 payload（input_file 列表）不够，还得说清楚"接下来该做什么"（继续 extract）+"不该做什么"（别去 apply）。否则 LLM 只能凭 chat history 推断动作，推错的概率高于零——尤其是带 #25 #26 这种新流程之后，LLM 训练数据里没见过的对话路径会触发各种意料外的 hallucination。这条原则同样适用于将来加新气泡（codegen 选 variant 之后等）。
    - **smoke 验证**：人工测试场景：① 走 extract 全流程（FileSelector → baseline → 无冲突 → Excel）确认不再弹"是否生成 ARXML"5s 倒计时假气泡；② #21/#23/#24/#25/#26 各自的 regression 不受影响（只改了 user message 文案 + SKILL.md 一条 hard rule，没碰任何脚本/状态/envelope/UI 组件代码）。

30. **SKILL.md §7 codegen 汇报硬规则加强（v13，2026-05-12 20:15）**：v12 modify 流程跑通后用户立即跑 codegen，3.5 分钟后 codegen `success=true` 完成（`CanTSyn_Cfg.c/h` + `_PBcfg.c/h` 已落 `<PVER>/_builds/<variant>/_out/`）。但 LLM 收到 tool_result 后**不汇报最终结果**，反吐了一段 markdown："🛠️ 代码生成进行中... / ⚠ 等待最终结果 / 代码生成通常需要 30-60 秒完成。请稍候..."的假状态卡片。用户等了 5 分钟看不到动静问"卡住了吗"。
    - **根因（LLM 行为问题，非脚本 bug）**：SKILL.md §7 已经有"严禁行为：❌ 写代码生成已启动 / 正在执行 / 构建流程进行中 / 请稍候…"但太轻描淡写，LLM 仍犯。可能 LLM 看到 envelope `message` 字段是脚本 stdout 中段（`AEEE-Pro rebuild ...` + `Clean 阶段正在进行中...`）误判为"还在跑"，没去 envelope 顶级 `success=true` 字段定结论。
    - **加固方案（v13）**：SKILL.md §7 "汇报" 节前置加一段 **【最高优先级硬规则 — codegen tool_result 处理】**，含 4 个加强点：
      1. **事实约束**：明确"tool_result 到达 LLM 时 subprocess 已退出"，**不存在"还在跑"** —— 杜绝 LLM 自由发挥。
      2. **机械执行流程（不要 reasoning）**：
         - 第 1 步看 envelope `success` 字段二选一汇报
         - 第 2 步从字段填模板（`summary_line` / `codegen_output_dir` / `codegen_output_files` / `arxml` / `backup_path` / `codegen_exit_code`）
         - 第 3 步绝对禁止"等待 / 几分钟 / 请稍候"任何措辞
      3. **反面例子（5 条 v12 真实违规复刻）**：把"## 🛠️ 代码生成进行中... / ⚠ 等待最终结果 / 当前阶段: Clean 阶段正在进行中... / 代码生成通常需要 30-60 秒完成 / 请稍候... (工具正在后台执行中)" 直接列成"❌ 这些都是违规"，让 LLM 看到自己之前写过的字面就知道不该写。
      4. **正面例子（2 条满足规则的 ✓ / ✗ 模板）**：明确"对的回复长这样"，LLM 直接 cargo-cult。
    - **新加 ❌ "严禁渲染进度卡片"**：扩 "严禁行为" 列表加两条更细的禁令——
      - 含 "📊 执行状态 / 当前阶段 / ⚠ 等待最终结果 / 请稍候 / 请等待 / 工具正在后台执行" 任一关键词的 markdown 卡片**都是违规**，必须用上面正面例子的 ✓/✗ 简短模板代替
      - 把 envelope 的 stdout 中段（"Clean 阶段..." / "Phase X..."）当"当前状态"播报——那是历史日志，**结果在 envelope 顶级 success 字段 + stdout 末尾 FINAL STATUS**
    - **不动后端**：是纯 SKILL.md 加固，没碰 timesync_codegen.py。FINAL STATUS 块脚本一直在打，envelope `success` 字段也一直对——只是 LLM 之前不严格按 SKILL.md 行事。
    - **smoke 验证（人工）**：下次再跑 codegen，看 LLM 收到 tool_result 后第一句话是不是 "✓ codegen 成功" 或 "✗ codegen 失败"。如果还是吐"进行中..."→ 加更狠的硬规则（比如让 timesync_codegen.py 在 envelope `summary_line` 里强制塞警告"⚠ LLM 必须立即按 SKILL.md §7 模板汇报，禁止任何 '进行中' 措辞"，让 LLM 看 system prompt 也看 user-facing message 都被提醒）。
    - **教训沉淀（设计原则补丁）**：**LLM 不严格遵守"严禁行为"型轻文本规则**。要让规则真正生效，需要：① 给"机械执行流程"消除 LLM 的 reasoning 空间；② 给"反面例子"用 LLM 实际写过的违规字面，让它"在镜子里看见自己"；③ 给"正面例子"完整模板让 LLM cargo-cult。这条原则同样适用于其他需要 LLM 严格执行的 SKILL.md 规则——之前 #28 part 5 hot-fix v8 改 user message 协议头时就用了"反面 / 正面例子" 模式，效果好。

31. **codegen 改"SARA Input immutable + PVER 内 ARXML 从 variants.mic 解析"（2026-05-14）**：用户指出 input 是输入不可被修改，代码生成时应该从 output 拿 modified 写到 PVER 真位置，**不要再覆盖 SARA Input**。
    - **触发场景**：用户检查 SARA Input 目录发现 `Input/CanTSyn_EcucValues.arxml` 旁边累了 4 个 `.bak_<ts>` 文件——是 codegen 反复覆盖留下的"历史伤痕"。
    - **根因调研（2026-05-14 全过程）**：
      1. `bsw_codegen.cmd` 的命令格式 `-cdgb <action> -p <PVER> -m <variant> -r <recipes>` **不接受任何 ARXML 路径参数**——AEEE Pro 是从 PVER 项目内部固定路径读 EcucValues。
      2. SARA Input 的 `StbM_EcucValues.arxml` hash 与 PVER `cubas_Config\StbM_Cfg\cfg\base\StbM_EcucValues.arxml` **不一致**——证明 SARA Input 不是 PVER 的工作副本，是用户自己维护的 baseline 快照。
      3. 老 codegen `_replace_arxml(modified, Input/<Module>_EcucValues.arxml)` 把 modified 复制覆盖 SARA Input → 但 AEEE Pro 不读 SARA Input → **这一步对实际 codegen 结果完全无影响**。也就是说之前用户说"codegen 跑通了"其实跑的是 PVER 里的旧 ARXML，SARA 的 extract/apply/modify 改的参数从来没真正生效过！
      4. PVER ARXML 的真路径不是简单 `<pver>/cubas_Config/<Module>_Cfg/cfg/base/<Module>_EcucValues.arxml`，要看 variant：
         - StbM 在 ZEEKR CC1E variant 下：`ecucvalue_files/cubas_Config/StbM_Cfg/cfg/base/StbM_EcucValues.arxml`
         - CanTSyn 在 ZEEKR CC1E variant 下：`ecucvalue_files/cubas_Config/StbM_Cfg/cfg/base/StbM_CanTSync_EcucValues.arxml`（**注意命名带 `c` — `CanTSync`，跟 SARA Input 的 `CanTSyn` 写法不一样**；跟 StbM 同目录不是独立 `CanTSyn_Cfg/`）
         - 还存在 `StbM_CanTSync_EcucValues_slave.arxml` 变种（slave 角色），CC1E variant 不启用
    - **PVER 通用解析机制 — variants.mic**：用户给的关键提示。`<pver>/_metadata/mic/variants.mic` 是项目通用文件，结构：
      ```
      [common]
      item:ecucvalue_files/.../X.arxml = [true]      ← 所有 variant 都启用
      ...
      [conf:Zeekr_CC1E]
      item:ecucvalue_files/cubas_Config/StbM_Cfg/cfg/base/StbM_EcucValues.arxml = [true]
      item:ecucvalue_files/cubas_Config/StbM_Cfg/cfg/base/StbM_CanTSync_EcucValues.arxml = [true]
      item:cubas/.../whatever:flag = [VS_AUTOSAR_VERSION==45]    ← 条件性启用，跳过
      ...
      ```
      解析规则：合并 `[common]` + `[conf:<variant>]`，按 module canonical 文件名过滤，只取 `[true]` 条件（条件性的暂跳过）。
    - **新加 helper（`timesync_codegen.py`）**：
      - `_parse_mic_arxml_items(mic_path, variant) -> list[str]`：解析 mic 返回相对路径列表，用 `_MIC_ITEM_RE` regex 抓 `item:<rel>.arxml = [<cond>]` 行，只 keep `cond == "true"`。
      - `_MODULE_TO_PVER_FILENAME = {"stbm": "StbM_EcucValues.arxml", "cantsyn": "StbM_CanTSync_EcucValues.arxml"}`：模块→canonical 文件名映射（CanTSyn 故意 master only 不含 `_slave`，CC1E master 场景；slave-only / dual-role variant 后续如果需要就加 flag）。
      - `_resolve_pver_target_arxml(pver, variant, module) -> (path, error)`：组合上面两个 helper，按文件名过滤 + 解析绝对路径 + 过滤实际存在 + 唯一性检查。0 个匹配 → "not found" 错误；多个 → "ambiguous" 错误（让 user 用 `--arxml` 显式指定）；唯一 → 返回 PVER 内绝对路径。
    - **主流程改造**：
      - **顺序调整**：原来 `_autodiscover_paths` 第一步就解析 SARA Input ARXML，现在挪到 `_resolve_pver` + `_resolve_variant` 之后（PVER + variant 拿到才能调 mic 解析）。
      - **Special case 顺序**：missing PVER → missing variant → **新加：missing module（PVER 解析需要 module 选 canonical filename）** → mic 解析（失败 emit `needs_paths` ACTION REQUIRED）→ 老的 `_autodiscover_paths` 只剩 modified 推导 → missing _new.arxml（needs_apply）。
      - **`_autodiscover_paths` 简化**：删掉 "从 SARA Input 取 arxml" 那段；arxml 必须由 caller 提供（要么 `--arxml` 显式，要么主流程 mic 解析后注入）。modified 推导逻辑保持不变。
      - **不留 SARA Input fallback**：mic 解析失败**不**回退到 SARA Input —— 设计原则是"input 不变"，回退会破坏原则。报 ACTION REQUIRED 让用户传 `--arxml`。
      - **envelope 新字段** `arxml_source`：`"arg"` (用户显式 --arxml) / `"pver_mic"`（mic 解析推导），让 LLM / 用户能看出 codegen 写的是哪份 ARXML。
      - **Startup log 新行** `[info] target policy = SARA Input is read-only; backup + replace target the PVER ARXML above.`：每次跑 codegen 都在 log 顶部明示这条政策，避免任何混淆。
    - **smoke 验证（2026-05-14 跑通）**：
      - [1] `_resolve_pver_target_arxml(pver, "Zeekr_CC1E", "stbm")` → `cubas_Config\StbM_Cfg\cfg\base\StbM_EcucValues.arxml` ✓
      - [2] `_resolve_pver_target_arxml(pver, "Zeekr_CC1E", "cantsyn")` → `cubas_Config\StbM_Cfg\cfg\base\StbM_CanTSync_EcucValues.arxml` ✓（master only，无 _slave）
      - [3] `_resolve_pver_target_arxml(pver, "NoSuchVariant", "stbm")` → None + 含人话错误信息 ✓
      - [4] 主流程跑 `--module cantsyn --modified <nonexistent>` → 走完 PVER 解析 + autodiscover_paths → 在 needs_apply 退出，envelope `success=true + needs_apply=true` ✓（如果 PVER 解析失败会更早 emit `needs_paths`，所以走到 needs_apply 就证明解析成功）
    - **回顾意外副作用**：用户说 codegen "跑通了"是相对的——确实生成了 C 文件，但生成的是 PVER 旧 ARXML 对应的 C 文件，**不是 SARA extract/apply/modify 改的参数对应的 C 文件**。这意味着之前所有 timesync 工作流的"端到端验证"其实都跳过了 codegen 端的真实验证。这个 fix 之后第一次跑 codegen 才是真的"端到端跑通"——用户务必跑一遍 smoke 确认 PVER ARXML 真被改 + 生成的 C 反映了改动。
    - **遗留 / 待办**：① 多 variant / 多角色（master+slave 都启用）场景没测——目前 `_resolve_pver_target_arxml` 在 ≥2 个 existing 时会报 ambiguous 让用户传 `--arxml`，未来如果常见可以加 `--role master|slave` flag 自动选；② 条件性 mic item（如 `[VS_AUTOSAR_VERSION==45]`）现在跳过——如果将来发现某个 PVER ARXML 是 conditional 启用导致解析不到，需要加 condition evaluator 模拟 mic 的条件展开；③ `_MODULE_TO_PVER_FILENAME` 映射表是硬编码的 (cantsyn 命名 ZEEKR-style `StbM_CanTSync_*`)——其它 OEM/PVER 命名可能不同，将来加新 PVER 时按需扩；④ 用户老 SARA Input 里累的 4 个 `.bak_<ts>` 文件可以人工清理（已经没意义）；⑤ apply 阶段产出的 `Input/CanTSyn_EcucValues.arxml.bak_*` 历史文件**不再产生**，但**之前的不会自动删**——用户嫌乱可手工 `rm Input/*.bak_*`；⑥ 需要写一个迁移工具帮用户把 SARA Input 的 baseline 与 PVER 真 ARXML 同步检查一次（diff 工具就够），但 MVP 先不做。
    - **教训沉淀（设计原则补丁）**：**搞清楚"工具链真正读什么文件"必须前置到设计阶段**。本次 codegen 路径错配能藏住几个月，是因为 codegen 端"看起来跑通了"——但跑通的是 PVER 旧值，不是 SARA 改的值。下次接外部工具（AEEE Pro / CDGB / RTE 等）前必须先回答："这个工具实际读哪个文件？"，不能想当然假设 SARA 自己的目录结构对应它的输入路径。验证方法：① 看工具命令行参数（如本次 `bsw_codegen.cmd` 不接受 ARXML 路径就是关键证据）；② hash 比对（SARA Input vs PVER ARXML hash 不同直接证伪了"它俩是同一份"的假设）；③ 跑一次 codegen 然后 diff 生成的 C 文件验证它真的反映了 SARA 端的改动（**这条之前漏做了**）。

32. **extract LLM 调用挂死防护：`LLM_REQUEST_TIMEOUT` + chunk elapsed log（2026-05-14）**：用户截图显示 cantsyn extract 在 baseline pick 选好 → 6 分 23 秒后报失败，截图 LLM 给出"配置数据量过大 / 脚本逻辑缺陷 / 资源阻塞 / 环境负载 / 调超时为 600s"等"原因分析 + 修复建议"。
    - **诊断三步走**：
      1. **LLM 给的'原因分析'是幻觉**：脚本里根本没有"cubas_timesync_workflow 超时阈值"配置项，调任何"600s"都不会修任何东西。这是 NOTES.md #19 / #25 描述过的 LLM 看到失败编造原因典型行为。第一步必须先排除幻觉。
      2. **LLM 网关连通性 OK**：直接 ping `https://app01-co0611-msp-cn.app.bosch.com/v1/chat/completions` 0.6 秒返回 200，网关无问题。
      3. **命令行复现**：直接命令行跑 `python timesync_extract.py --module cantsyn --input ... --baseline-arxml ...`（用户选的那份候选 1 = `Input/CanTSyn_EcucValues.arxml`），17 秒就完整跑完 + 正确 emit `success=true + needs_confirm + 5 个冲突` envelope。**脚本逻辑无 bug**。
    - **真正根因**：`_llm_client.py::create_llm` 创建 `ChatOpenAI(...)` 时**没传 `timeout` / `request_timeout`**，langchain 默认是 None → openai SDK fallback 600s（10 分钟）；又有 `max_retries=2`。组合效果：单 chunk 真挂住会 60s × 3 重试 = 至少 3 分钟；如果挂在 `request_timeout=None` 的连接上能 10+ 分钟。`_extract_pipeline` 用 `ThreadPoolExecutor(max_workers=4)` 并发跑 chunks，as_completed loop 等任一 future 完成；某个 chunk 挂死整个 loop 等。SARA framework `DEFAULT_TIMEOUT=120s`（实际值不是 SKILL.md 写的 300s ——这是个旧的不一致，本次顺手修了）但 LLM 调用时显式传了 `timeout=600` 拖到 6 分钟。
    - **改动（最小创伤）**：
      - **`_llm_client.py`**：
        - 加 `LLM_REQUEST_TIMEOUT` 环境变量（float，默认 60s）→ `ChatOpenAI(timeout=...)` 的 per-call HTTP timeout，单 chunk 不再可能挂超过 60s。
        - 加 `LLM_MAX_RETRIES` 环境变量（int，默认 1，原硬编码 2）→ 总挂时长上限从 180s（initial+2×60）降到 120s（initial+1×60）。
        - 模块 docstring 写明 NOTES.md #32 + 调高的方法，方便未来排查。
      - **`cantsyn_llm_extractor.py::_extract_pipeline`** + **`stbm_llm_extractor.py::_extract_pipeline`**：
        - `_process_chunk` 起前用 `_chunk_start[idx] = time.monotonic()` 记 start time，外层 as_completed loop 算 `elapsed`，log "Chunk i/N done after Xs" 或 "Chunk i/N FAILED after Xs: ExceptionType: msg"。
        - 关键：之前 stderr 只看到 "Processing chunk 3/6 ..." 然后没下文，用户 / LLM 完全不知道哪个 chunk 挂；现在每个 chunk 完成 / 失败都打 elapsed + 错误类型，5 分钟后只要看 "Chunk 3/6 FAILED after 60.1s: ReadTimeout" 就立刻定位。
        - 两边对称改动（Stbm 没出过这个问题，但同样脆弱所以一起加）。
    - **smoke 验证（命令行 7 秒跑通）**：
      - 跟原来一样不传 LLM 环境变量 → 全 chunk fallback regex → 7 秒 emit 5 conflicts envelope ✓
      - 每个 chunk 都有 "Chunk N/6 done after 0.0s" 日志（fallback 路径瞬间完成所以 0.0s）✓
      - exit code 0 + envelope shape 不变 ✓
    - **未真正测过的 corner**：因为命令行没 LLM 跑不到真 LLM 调用 + timeout 触发；用户按本次提议在 SARA UI 重跑实际 cantsyn extract 才能验证 60s timeout 真生效（如果挂住会看到 "Chunk i/N FAILED after 60.1s: APITimeoutError"）。如果还是 6 分钟左右，说明 timeout 没传到位，需要检查 ChatOpenAI 版本支不支持 `timeout=` 参数（langchain-openai ≥ 0.1 应该都支持）。
    - **顺手修 SKILL.md 不一致**：第 511 行写 "`run_skill_script` 默认 300s"，但 framework `DEFAULT_TIMEOUT = 120s`（agent/subprocess_tool.py 第 39 行）。改成"默认 120s"。
    - **遗留 / 待办**：① langchain `ChatOpenAI` 在新版本里 `timeout` 参数名是 `request_timeout` 还是 `timeout` 视版本而定——本次写 `timeout=` 测试通过（命令行 fallback 路径没触发到，但 langchain ≥ 0.1 都接受 `timeout` 关键字）。如果用户重跑发现 timeout 不生效，回退到 `request_timeout=` 或同时传两个；② 条件性细化：当前 60s 是粗粒度，未来可以按 chunk 大小自适应（小 chunk 30s 大 chunk 90s）—— 但 MVP 一刀切就够；③ 加 retry log："Retry 1/1 after Xs"，避免用户觉得"是不是又卡了"；④ ThreadPoolExecutor 整体 wall-time 上限：当前没设，挂的 chunk 会被 timeout 拉回但其它 chunk 可能继续跑——理论上整体最多 max_workers × per_chunk_timeout × (retries+1)，可控。
    - **教训沉淀（设计原则补丁 + 跨 skill 经验）**：**任何调外部 API 的 client 都必须显式设 timeout**，不要相信库默认值（langchain 默认 None / OpenAI SDK 默认 600s 都太宽松，不适合交互式工作流）。**任何并发执行单元都要打 elapsed 日志**，不打 elapsed 的 stderr 是黑盒，挂了用户只能瞎猜。**LLM 看到失败 99% 编原因**——所以 framework 给 LLM 的 error envelope 必须含**结构化字段**（具体 chunk index、elapsed、ExceptionType），让 LLM 不需要"reasoning"也能把诊断信息原文转给用户，而不是发挥"创造力"自编。这条原则跟 §8 #30 "codegen 汇报硬规则加强"同源——都是"消除 LLM reasoning 空间"。

33. **extract 多文档并行 + SARA subprocess timeout 兜底（2026-05-14 #32 后续）**：#32 上线后用户截图新一轮：cantsyn extract baseline pick 之后 5 分 40 秒 → "气泡又没了"。LLM 又编了一段"配置数据量过大 / 脚本逻辑缺陷 / 资源阻塞 / 调超时为 600s"的原因分析（**完全是幻觉**——脚本根本没"cubas_timesync_workflow 超时阈值"配置项）。
    - **诊断方法**：直接读 SARA 后端 log（`<project>/temp/log.txt`，由 `_write_project_log` 写入）拿到完整事件序列，避免被 LLM 幻觉带偏。
    - **找到三个真相**：
      1. **第一次失败真因 = SARA framework subprocess timeout 300s**（log line `工具执行超时（300s）/ Tool timed out after 300s`）。LLM 调 `run_skill_script` 时显式传了 `timeout=300`，到点 SARA 强杀脚本——**不是脚本卡死，是被外部杀**。
      2. **第二次 4 分 38 秒成功 emit envelope**（log line `success=true ... 检测到 5 个参数冲突 ... Tmp files: [...]`）—— SSE tool_result event **真的到达前端**了，但前端 BulkConflictPicker 没渲染。用户看到的"⚠ ... 需要确认"卡片是 `progress_reporter` 持久化的 AIMessage 通过 history recovery (line 1395 ChatPanel.js sendMessage finally) 拉回来的。
      3. **#32 加的 LLM_REQUEST_TIMEOUT=60s 实际生效了**（Python 验证 `ChatOpenAI(timeout=60)` → `c.client.timeout = 60.0`）。4 分 38 秒不是 chunk 挂死，是**两份文档串行处理**（`for f in input_files` line 106）×（6 chunks ÷ 4 workers ≈ 2 batches × ~60s）= ~240s 真在 LLM 跑。
    - **修法（最小创伤但根治 timeout 病灶）**：
      - **多文档并行（cantsyn + stbm 对称）**：`for f in input_files: _extract_pipeline(f)` → `ThreadPoolExecutor(max_workers=min(N, 4)) + list-position-preserved per_file_dicts[idx] = fut.result()`。两份文档变并行后 max(per-doc time) ≈ ~120s 远低于 SARA 300s timeout。单文件 fast-path 跳过 executor 开销。
      - **SKILL.md 硬规则**：FileSelector 提交后 + baseline pick 续跑后两个最高优先级硬规则**显式要求 `timeout=900`**（15 分钟 buffer）。SARA framework `DEFAULT_TIMEOUT=120s` 不够，LLM 默认 `300s` 也太紧。900s = "再慢的网关也不应该撑死的"上限，配合 LLM_REQUEST_TIMEOUT=90s × max_workers=4 × ~6 chunks × 2 docs 算下最坏 ~270s + buffer，还有 10x headroom。
      - **`_llm_client.py` 双保险**：同时传 `timeout=request_timeout` 和 `request_timeout=request_timeout` 给 ChatOpenAI。verified langchain-openai 1.1.13 的字段名是 `request_timeout`，但 `timeout=` 是接受的 alias（pydantic auto-map）；不知道未来版本会不会变，传两个最稳。默认从 60s 调到 90s（用户实测 Qwen3.5 reasoning chunk 真要 ~50s，60s 太 borderline）。
    - **保留未根治：气泡为什么没渲染**：当前推断 SSE event 应到了前端（envelope 完整），但 BulkConflictPicker 没渲染。两个可能性：
      1. SSE 真的没到前端（虽 sync path 有 15s ping + sse-starlette 自带 keep-alive，理论不应该断；可能某层 buffer 把 `event: ping\ndata:\n\n` 这种小帧给 buffer 了）—— 待验证。
      2. React render BulkConflictPicker 时静默抛错—— 待用户开 dev-tools 看 console 才能定性。
      
      本次没改前端 / 没动 progress_reporter。**期望**：当 timeout 修法上线后，多数场景气泡能正常出（因为 5 分钟 → 2 分钟，SSE 即便有 buffer 也来得及 flush）；如果用户在并行后跑还是没气泡，再开 dev-tools 单独排查。
    - **smoke 验证（命令行 3.8 秒）**：
      - 两份文档并行启动（log 时间戳同秒 18:38:22 同时跑两个文档的 chunks），exit 0 + envelope shape 不变 ✓
      - Per-doc thread name = `extract_doc_*`（便于 stderr 区分哪个文档的 chunk log）✓
      - 单文件 fast-path 跳过 executor（`if len(input_files) <= 1`），不引入退化 ✓
      - regression 5 conflicts envelope 同上次 ✓
    - **遗留 / 待办**：① 用户重启 SARA web 跑实战验证：理想情况 baseline pick 之后总时长降到 ~2 分钟，气泡正常出（因为没踩到 timeout）；② 如果实战还是没气泡 → 必须开 dev-tools 看 SSE Network 流是否含 `tool_result` event + console 是否有 React error；③ progress_reporter `⚠️ ... 需要确认` AIMessage 仍在持久化 + history recovery 拉它，气泡正常时这条会重复（白卡片 + 气泡同时出现）—— 不致命但视觉冗余，将来可考虑去掉持久化只保留 SSE event；④ baseline pick 续跑时用户取消 / 网络真断 → 用户再次发命令脚本会报"session sid 不存在"，目前没好办法恢复 session（cleanup_session 已经清了），需要重新跑 extract；⑤ Bosch MSP 网关具体 timeout 不明，60s/90s 都是经验值，未来加 LLM 网关连通性 + 实际响应时间监测，自适应调 timeout。
    - **教训沉淀（设计原则补丁）**：**LLM 编原因分析的"原因"几乎 100% 不可信**，必须反向走真实证据链——读 framework log（`<project>/temp/log.txt`）、命令行复现、网关 ping 测试 —— 才能定位真相。这次 LLM 自编的五个"原因"（数据量大 / 死循环 / 资源阻塞 / 环境负载 / 调超时为 600s）**没有一个**是对的，真相是 SARA framework subprocess timeout 显式杀死。同样的"读真实证据链"方法适用于 #30 codegen 汇报错乱 / #19 文件名 hallucination —— 都是先证伪 LLM 的解释，再找真实因果。**在告诉用户原因前必须先验证 LLM 的解释**。

34. **picker 不弹的两个独立病灶（2026-05-14 #33 后续，重启 SARA 实战）**：用户重启 SARA + 跑完整 extract，FileSelector / baseline picker 都正常弹，但 4 分 11 秒 LLM extract 跑完后 conflict picker **只显示"⚠ ... 需要确认"白卡片，没渲染 BulkConflictPicker UI**。手敲 `--resolution-id=<sid> --picks="-1,..."` 想绕过 → argparse 报 `argument --picks: expected one argument`。修完 argparse 后再发命令 → SSE 流 `BodyStreamBuffer was aborted`，第二次重发卡死，整个 SARA 后端阻塞，必须 `Stop-Process -Force` 强杀重启。重启后新对话 + 同一条命令 + 新 _normalise_argv → 一路通到 domain picker（**正常弹了**）+ 最终 Excel。
    - **病灶 A：argparse 不接受以 `-` 开头的 flag value**：LLM 把 `--picks="-1,-1,-1,-1,-1"` 转成 tool_call args[] 时拆成 `["--picks", "-1,-1,-1,-1,-1"]`（空格分隔，等号丢了），argparse 看到 `-1` 开头就当成另一个 flag，报 expected one argument。同问题潜伏在 `--baseline-pick`、`--domain-pick`、`--pages` 上（值都可能以 `-` 开头）。
      - **修法**：`timesync_extract.py::_normalise_argv` 加 `_NEEDS_DASH_GLUE` 集合（`{"--picks","--pick","--domain-pick","--baseline-pick","--pages"}`），对这些 flag 后面跟着的、以单个 `-` 开头（不是 `--`）的 token 自动 glue 回 `--flag=-value` 形式。pre-pass 先 glue，再走原 alias map。其它 flag 不动，已带 `=` 的 token 不动，不影响别的合法用法。
      - **smoke (8 cases)**：`["--picks","-1,-1,-1,-1,-1"]→["--picks=-1,-1,-1,-1,-1"]` ✓ / `["--picks","0,1,2"]→不动` ✓ / `["--baseline-pick","0"]→不动` ✓ / `["--baseline-pick","-1"]→["--baseline-pick=-1"]` ✓ / `["--module","cantsyn","--input","a.pdf"]→不动` ✓
    - **病灶 B：4 分钟+ 的 SSE 长流被浏览器 abort / 代理 buffer**：`BodyStreamBuffer was aborted` 是 fetch 流式 response 的 reader.read() 被中断的 DOMException。前端 SSE 解析循环（ChatPanel.js line 1126 `while(true)`）退出 → 后续到的 `tool_result`/`done` event 全丢 → "思考中..."永远转。**LangGraph 后端没死**——它把后续 event push 到 sse-starlette 的内部队列，但 client 已断开，event 阻塞队列 → 同 thread 后续请求全排队进不来 → 整个后端假死。`Stop-Process` 强杀 + `start.bat` 重启是唯一办法。
      - **绕过**（用户没气泡时的应急）：手敲 conflict 续跑命令 `timesync_extract.py --resolution-id=<sid> --picks=<csv>`。session id 在白卡片文字里写着，conflict tmp dir 在 disk（不依赖 langgraph thread checkpoint），新对话也能续上。domain pick 同理：`--domain-pick-id=<sid> --domain-pick=*`（全选）/ `--domain-pick=""`（跳过）/ `--domain-pick=Domain1,Domain2`。
      - **未根治**：SSE 流被 abort 的根因没修。可能 (a) Bosch 内网 HTTP 代理对长连接有 idle timeout、(b) Chrome 自身对 fetch ReadableStream 有上限、(c) sse-starlette 的 ping 间隔不够（默认 15s 但实测仍被切）。MVP 阶段绕过办法 = 让用户知道手敲命令能续上 + 让脚本发 keep-alive 心跳进度行（短期方案）。长期方案：把 LLM extract 拆成 pre-bubble (`needs_progress=True` envelope, exit 0, save state) + continuation 两段，extract 期间不挂 SSE 长连接 —— 但对当前架构是大重构，先记住。
      - **诊断侧线索**：浏览器 console 干净（没 React error），SSE 流被切是 fetch 层 silent failure，前端不会 throw。最可靠的诊断 = dev-tools Network → 选 stream 请求 → 看 Response 是否在 `event: tool_result` 之前就断了；或 `Stream` tab 看时间线最后到哪个 event。
    - **辅助诊断（已删的临时插桩）**：临时给 ChatPanel.js 加了两段 `console.log("[tool_result evt]", ...)` / `console.log("[needs_confirm route]", ...)`、给 chat_handler.py 加了 `data_keys / needs_confirm / needs_selection` 字段写到 project log。验证完根因（病灶 B 的 abort 不是前端 routing 问题）后**已全部移除**，避免污染 log + console。诊断手段记在这里：未来再遇 picker 不弹，先重启 SARA + 让用户开 dev-tools Network 看 SSE 流是否完整到达 `event: tool_result`，**比加 console.log 重新跑更高 ROI**（重跑要 5+ 分钟）。
    - **遗留 / 待办**：① SSE 长流 abort 根治（拆 extract 为 pre-bubble + continuation）；② SKILL.md §3.1 conflict / §3.3 domain 续跑命令模板示例改成**不带引号**（避免 LLM 拆掉等号），同时强调"如果命令报 expected one argument 错就改成 `--picks=-1,...` 形式"——但有了 `_NEEDS_DASH_GLUE` 兜底已经不强制；③ 把"picker 不弹时手敲命令"加到 SKILL.md 用户排错指南。
    - **教训沉淀（设计原则补丁）**：**任何 CLI 接受可能以 `-` 开头的值时都要测裸空格分隔的 case**——argparse 默认行为是把 `-` 开头的 token 当 flag，就算用户写了 `--flag="-value"`，下游 shell/LLM/tool_call adapter 任何一层把引号剥了都会触发问题。给定值域包含负数 / 哨兵（如 `-1` SKIP_PICK）/ 短选项形态时，必须在脚本入口做 `_normalise_argv` 兜底 + 命令行测试 verify。**SSE 长流不可靠**——浏览器 fetch ReadableStream + 企业代理组合下任何 >2 分钟的 single-shot stream 都可能被 abort，真正的 long-running tool 应该用 pre-bubble + polling 模式，不要赌 SSE 不断。MVP 阶段至少提供"手敲命令绕过"的逃生通道（session 状态写 disk）。

36. **SSE 长流被 abort 的根治：disk 持久化 tool_result + 前端断线自动 recovery（2026-05-14 NOTES #34 病灶 B 根治）**：NOTES #34 病灶 B 稳定复现——只要 LLM extract 跑超过 ~3 分钟（用户最新一次 21:41→21:44 = 3 分 15 秒），picker UI 就不渲染，浏览器 fetch ReadableStream 被 abort，前端没收到 `tool_result` event。手敲命令绕过有效但每次都麻烦。本次决定走 B 方案根治（前端自动重连 + 断线后从 disk 拉漏掉的 tool_result）。
    - **设计**：后端每次 emit `tool_result` SSE event 时**同时**写一份到 `<repo>/temp/sse_events/<sid>.jsonl`（per-session JSONL，append-only，bounded 50 entries / 1h）。前端 fetch `reader.read()` 抛异常时不再静默吞 + 加自动 recovery：等 5 秒（让后端 LangGraph 把后续 event flush 到 disk）→ poll `/api/agent/chat/<sid>/events?since=<streamStartTs>` → 把每个返回的 `tool_result` event 通过同一个 `processToolResultEvent` helper 渲染（picker / tool toast / 文字气泡都自动恢复）。
    - **后端文件**：
      - **新文件 `agent/event_store.py`**：`record_event(sid, event)` / `read_events_since(sid, since)` / `_maybe_prune` / `clear_session`。每个 session 一把锁 + bounded 重 retention（50 events 或 1h，过则 prune）。失败永远不抛（写盘是 secondary path，不能拖累 SSE 主路径）。
      - **`web/chat_handler.py`**：sync worker thread (line 411) + async astream path (`_shape_node_update`, line 538) 两处 `tool_result` SSE emit 都加 `_record_sse_event(session_id, sse_event)` 调用。两处必须同步改，否则一种 transport 路径会漏。
      - **`web/server.py`**：新 endpoint `GET /api/agent/chat/{session_id}/events?since=<ts>`。返回 `{events: [{ts, event, data}, ...]}`，oldest-first 排序，`since` 之前的事件被过滤。
    - **前端文件 `web/static/js/components/ChatPanel.js`**：
      - **抽 `processToolResultEvent(evtData)` helper**（~120 行 routing 逻辑，含 needs_selection / FileSelector / DomainPicker / BulkConflictPicker / ConfirmGenerate fallback / tool toast 全套）。Live SSE 循环 `if (evt === "tool_result")` 直接调它；recovery 路径 `for (const e of recovered) processToolResultEvent(JSON.parse(e.data))` 复用同一份。**关键设计**：唯一一份 routing，避免 live 和 recovery 路径 drift。
      - **catch 块区分 user abort vs stream tear**：`abortRef.current.signal.aborted` 为 true 是用户点 Stop（不 recovery），否则就是被 fetch 自己抛的 DOMException（BodyStreamBuffer was aborted / NetworkError），这种**触发 recovery**。stream tear 时把 thinking bubble 文案改成 "网络断开，正在尝试恢复... (<error>)" 而不是直接红色"请求失败"。
      - **finally 块加 recovery 流程**：`needsEventRecovery = !streamAbortedByUser` → 等 `setTimeout(5000)` → fetch events → 过滤 `tool_result` → 逐条 `processToolResultEvent`。**幂等保护**：recovery 只在 stream tear 时触发，正常完成 stream 时不调（避免 picker 被加 2 次）。如果 events 拉到 0 条 → 写 "请求中断且服务端无完成结果可恢复，请重发命令" 让用户清楚知道要重发。
      - **streamStartTs**：`Date.now() / 1000 - 5`，5 秒 back-buffer 兜住前后端时钟漂移（server-side wall-clock 和浏览器 wall-clock 通常差 < 几秒）。
    - **smoke (4 cases)**：① `record_event` / `read_events_since` round-trip ✓；② `since` 严格 `>` 过滤（同 ts 不重复）✓；③ prune 在 60 events 时截到 50 ✓；④ E2E：模拟 SSE 中断（`tool_start` 后断流，5 秒后写 `tool_result` 含 domain_pick payload）→ recovery 拉到 1 条 tool_result，含 needs_confirm + domain_pick.sid + choices ✓。
    - **覆盖范围**：解决所有 timesync extract 长 LLM 调用后 picker 不弹的场景（conflict / domain / 最终 confirm）；不解决其它 long-running tool 类型（nvm_build 也走 SSE 但用 polling progress 不靠 tool_result event 渲染所以不受影响）。**还没解决**：(a) extract 期间 LangGraph 仍占用同一 thread，用户在 stream tear 后**新发的命令**依然会 block 在 sse-starlette 队列直到旧 turn 跑完（要 force restart SARA 才能解开）—— 这是 LangGraph 同步执行 tool 的架构限制，B 方案不动；(b) 多个连续 tool_result 在同一 turn（比如 baseline pick 后的 conflict + domain）连续断流时只能恢复最新一份（`since` 用 streamStartTs 太宽会重复渲染老的，太严格会漏新的）—— 当前实现用 streamStartTs - 5s 偏宽，容忍一定重复（`processToolResultEvent` 的 `setMessages` 用 `Date.now() + Math.random()` 作 id，重复 picker 会渲染 2 次但用户能看到、不会漏）。
    - **教训沉淀（设计原则补丁）**：**任何 long-running 服务端动作的 transport 都需要 idempotent recovery channel**——SSE / WebSocket / HTTP long polling 都只是 ephemeral push，server 端必须有 disk-backed event log 让 client 能 catch up after disconnect。Disk-backed 比 in-memory queue 好：(a) server 重启不丢 event；(b) 多个 client / tab 都能拉同一份 event。Bounded retention（per-session 50 events / 1h）平衡了存储和 recovery 时间窗。**前端 SSE catch 必须区分用户主动 abort 和被动 stream tear**——前者 Don't recover，后者 Must recover。`AbortController.signal.aborted` 是这个区分的可靠标志（fetch reject 抛 DOMException 时 signal.aborted == true 当且仅当 ac.abort() 被显式调过）。

35. **slim envelope schema mismatch 让 _run_cantsyn/_run_stbm 把 success 误报 failed（2026-05-14 #34 后续）**：用户 baseline pick 0 之后 4 分 11 秒 LLM extract 跑完，实际 Excel 已生成（log 有 `Pipeline finalised` + `Saved Excel`），但 SARA 报"timesync_extract.py 失败"+ LLM 给出冗长"原因分析"（数据类型不匹配 + 流程逻辑缺陷 + 推测 domain pick 跳过 → **类型分析对、流程归因错**——是 schema mismatch，跟 domain pick 无关）。
    - **真因**：NOTES #28 part 5 hot-fix v7 (envelope slimming) 把 `cantsyn_llm_extractor.finalize_with_domains` 改成返回**slim envelope** —— `requirements` 字段从 `list` 预算成 `int`（`n_reqs = len(merged.get("requirements") or [])`，存 `out["requirements"] = n_reqs`）。但 `_run_cantsyn` line 343 没同步更新，仍按旧 schema `n_reqs = len(result.get("requirements", []))` 处理 → `len(int)` → `TypeError: object of type 'int' has no len()`。`_run_stbm` 同样症状（time_bases bucket 同病）。**整个 LLM extract + Excel 写盘都成功了**，只是最后一步 summary 转 envelope 崩，让 SARA 把 success 误报 failed —— 用户看到 ✗ 大红色 + LLM 编故事，但 Excel 实际已经在 Output 里能用。
    - **修法**：`_run_cantsyn` / `_run_stbm` 在 `_action == "success"` 分支直接 pass-through `result` 里预算好的整数字段（`global_params` / `timedomain_params` / `requirements` / `warnings` / `input_files_count`）给 `_finalise_result`，不要再走重算逻辑。同时给后向兼容路径加 `isinstance(reqs, list)` 防御 —— 旧测试 fixture 还会传完整 merged dict，避免 regression。
    - **smoke**：mock `extract_params_from_files` 返回 `{_action="success", requirements=8, ...}` slim envelope → `_run_cantsyn` 不抛 TypeError、返回正确 summary 字段 ✓。
    - **教训沉淀（设计原则补丁）**：**改 envelope schema 时 grep 所有 caller，不要只改 producer**。这次 v7 hot-fix 只改了 `finalize_with_domains` 的输出 schema（list → int），但调用链上的 `_run_cantsyn` line 343 / `_run_stbm` line 290 仍按旧 schema 重算，潜伏了 2 周才被触发（必须 baseline pick + 走完整个 LLM extract + 没冲突 + 没 domain pick 的窄路径才命中——因为路径上有 picker 时 line 332 短路 return 了）。补丁：每次改 producer schema 必须 `rg "result.get\(\"<field_name>\""` 全仓搜 caller，确保所有消费者一起更新。**LLM 报错"原因分析"里类型分析靠谱、流程归因不靠谱**——遇到具体 line + 具体 type error 时 LLM 能正确定位（`len()` 期望 list 收到 int 是确定性事实），但它解释"为什么是这样"时常常编（这次编了"流程跳过了 domain pick"，根本无关）。读 LLM 分析时**只采信确定性事实部分（line 号、type error 文本、stack frame），抛弃所有"推测"/"可能"/"流程逻辑"段落**。