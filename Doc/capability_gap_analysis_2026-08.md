# Octopus vs Claude Code / Codex 能力差距分析

> 分析日期：2026-08-30
> 基线：Claude Code（Opus 4.8，26 个 hook 事件，Agent Teams）与 Codex CLI（GPT-5.5，内核级沙箱，subagent workflows）
> 分析对象：`E:\MyTools\Octopus_new`（~17.8k 行 Python，29 个内置工具 + MCP 动态工具，16 个业务技能）

---

## 一、总体结论

Octopus 在**工具广度**（29 内置工具，覆盖办公/多模态/文档/截图/OCR，这两家都没有）和**上下文工程精细度**（分段归档 + 关键词召回的分层压缩，比 Claude Code 的单次 auto-compact 更细）上有真实优势。

差距集中在**运行时治理**和**可编程扩展性**两条线上：

| 维度 | 评价 |
|------|------|
| 工具广度与垂直场景 | **领先** — 桌面通知、截图 OCR、文档转换、Excel、定时唤醒 |
| 上下文压缩与记忆 | **领先** — 分段索引 + readback 召回 + step 级 /undo |
| 安全隔离 | **明显落后** — 无任何沙箱，super 模式等于裸奔 |
| 循环治理 | **明显落后** — 无轮数/预算熔断，只有提示词层面的"收敛规则" |
| 可编程扩展 | **结构性落后** — 无 hooks、无项目指令文件、无 subagent |
| 交互体验 | **落后** — 无流式、无 diff 预览、无 headless |

一句话：**工具是长板，运行时治理是短板**。工具数量已经超过主流，但"让工具被安全、可控、可扩展地编排"的那一层还没建起来。

---

## 二、能力对照矩阵

| 能力项 | Octopus | Claude Code | Codex CLI | 差距性质 |
|--------|---------|-------------|-----------|----------|
| 内置工具数 | 29 | ~15 | ~10 | 领先 |
| MCP 客户端 | 支持 STDIO/SSE | 原生 | 配置式 | 持平 |
| 技能/插件系统 | 16 个技能，元数据常驻 | Skills + Plugins，渐进披露 | AGENTS.md | 机制落后 |
| 上下文自动压缩 | 分段归档 + 关键词召回 | 单次 auto-compact | auto-compact | 领先 |
| 文件改动回退 | `/undo` step/run 双粒度 | checkpoint rewind | git 依赖 | 领先 |
| 权限模式 | manual/auto/super/ask 四档 | 权限规则 + hooks | suggest/auto-edit/full-auto | 持平 |
| **OS 级沙箱** | **无** | hooks 应用层拦截 | Seatbelt/Landlock 内核级 | **P0 缺失** |
| **循环轮数/预算熔断** | **无** | 有 max-turns | 有 | **P0 缺失** |
| **Hooks 生命周期** | **无**（26 事件 vs 0） | 26 个事件 | 有限 | **P0 缺失** |
| **Prompt Caching** | **无**（字段有，代码无） | 原生 | 原生 | **P0 缺失** |
| **子 Agent / 并行** | **无**（工具串行执行） | Agent Teams | subagent workflows | **P1 缺失** |
| **Plan Mode** | 无（仅 todo_write） | 有 | 有 | **P1 缺失** |
| **项目指令文件** | 无（仅全局 System/*.md） | CLAUDE.md 层级 + @import | AGENTS.md | **P1 缺失** |
| **流式输出** | 无（`stream: False`） | 有 | 有 | **P2 缺失** |
| **diff 预览** | 无 | 有 | 有 | **P2 缺失** |
| **headless / CI** | 无（强制起 UI 进程） | `-p` 模式 | `codex exec` | **P2 缺失** |
| 会话恢复 | 有（列表 + 选择） | 有限 | 有 | 持平 |
| 会话分叉 | 无 | 有 | 有 | P2 缺失 |
| 定时/循环任务 | `create_timer` 主动唤醒 | `/loop` | 无 | 领先 |
| 多模态输入 | 截图自动注入 + OCR + 粘贴 | 图片粘贴 | 多模态输入 | 持平 |
| 跨平台 | 仅 Windows | 全平台 | 全平台 | 落后 |

---

## 三、P0 安全与可靠性（必修）

### P0-1 无 OS 层沙箱，命令裸执行

**现状**：`Tools/bash_cmd.py`（709 行）与 `Tools/python_exec.py` 直接用 `subprocess` 执行，全局搜索 `sandbox|seatbelt|landlock|seccomp` 在 `Tools/`、`Common/` 下**零命中**。唯一的防线是 `LoopTask.__check_tool_permission`（`SessionManage/LoopTask.py:395`）的权限弹窗——而 config 当前是 `permission_mode = "super"`，即**全部放行**。

**影响**：Codex 用 Seatbelt/Landlock 在内核层强制隔离，模型被 prompt injection 也出不去；Octopus 的防线完全建立在"用户每次点确认"上，super 模式下这层也放弃了。

**建议**（按成本递增）：
1. **低成本**：在 `bash_cmd.py` 加命令黑名单/白名单分级（`rm -rf`、`format`、注册表写入、`curl | sh` 等），命中即拒绝并回传 LLM；同时把危险命令识别结果并入 `DESTRUCTIVE_TOOLS` 判定。
2. **中成本**：Windows 上用 Job Object + 受限令牌（Restricted Token）跑子进程，限制其可写路径到工作目录，配合 `CREATE_BREAKAWAY_FROM_JOB`。
3. **高成本**：接 Windows Sandbox / WSL 后端，把 `run_bash_command` 整体搬进隔离环境，只在需要时放行网络。

### P0-2 LLM 循环无轮数上限

**现状**：`SessionManage/LoopTask.py:758` `while not self.__Loop_end_condition:` —— 循环体内**没有任何 round 计数或 token 预算检查**。停止只依赖：
- 模型自己不返回 tool_calls（`__condition_reached`）；
- 用户在 UI 点取消。

系统提示词 `System/Role_CodeAgent.md` 里写了"连续三轮工具调用无新进展"和"同一工具对同一参数累计失败 3 次"，但**这只是提示词约定，代码层没有强制执行**。有意思的是，提示词里还写了命名规范示例 `SessionMaxRoundLimit`——说明作者自己设计过这个变量但没实现。

**影响**：模型一旦陷入重试循环（比如工具持续返回同类错误），会一直烧 token 直到用户手动取消。长会话下这是真实的经济风险。

**建议**：在 `LoopTask.start()` 里加三重熔断：
```python
# SessionManage/LoopTask.py，start() 的 while 循环内
SessionMaxRoundLimit = 50          # 单轮任务最大轮数
SessionMaxTokenBudget = 2_000_000  # 单轮任务最大累计 token

if round_number > SessionMaxRoundLimit:
    debug("触发轮数熔断", "warning")
    self.__send_ui(aup.RunError(message="已达单任务最大轮数，已强制停止"))
    break
if token_totals["total_tokens"] > SessionMaxTokenBudget:
    debug("触发 token 预算熔断", "warning")
    break
```
再补一条**停滞检测**：记录最近 N 轮的 `(tool_name, 关键参数)` 指纹，连续 3 轮重复即中断并回传"无进展，请给出最终答复"。

### P0-3 无 Hooks 生命周期（最大的结构性差距）

**现状**：`Tools/MainToolCall.py:64` 的 `Tool_Execute` 是一段 570 行的硬编码 `if/elif` 分发链。想加"写文件前自动跑 lint"、"提交前跑测试"只能改源码。

**影响**：Claude Code 有 26 个 hook 事件（PreToolUse / PostToolUse / Notification / Stop / SubagentStop 等）可挂脚本，这是它生态扩展性的根。Octopus 目前的可扩展性全靠"改 Python 源码 + 加技能"，缺一个用户级/项目级的拦截层。

**建议**：在 `LoopTask.__execute_tools` 的执行前后各插一个钩子调度器：
```
Common/hooks.py
  - load_hooks(cwd)          # 从 config/hooks.json + 项目 .octopus/hooks.json 读取
  - run_hook(event, payload) # PreToolUse / PostToolUse / Stop / UserPromptSubmit / SessionStart
```
优先级事件（够用即可，不必一次做 26 个）：`PreToolUse`、`PostToolUse`、`UserPromptSubmit`、`Stop`、`SessionStart`。
`PreToolUse` 返回非 0 时阻断工具执行，把 stderr 回传给 LLM——这与现有 `__check_tool_permission` 的拒绝路径完全同构，改动量不大。

### P0-4 无 Prompt Caching

**现状**：`config/config.json` 每个模型都有 `capabilities.supports_input_cache` 字段（部分为 `true`），但全仓库搜索 `cache_control` **零命中**（仅 `.venv` 里有 pip 的 cachecontrol 包）。每轮请求都把 system prompt + 29 个工具定义 + 全部历史**全量重发**。

**影响**：这是纯成本问题。29 个工具定义的 JSON schema 估计 6–10k token，加上 system prompt，每轮固定重发。一个 40 轮的任务，前缀部分就重发了 40 次。DeepSeek/Gemini/Anthropic 系都能吃缓存。

**建议**：在 `LLM/LLM_Com.py` 构造 payload 时按 `supports_input_cache` 注入断点：
- Anthropic 格式：`cache_control: {"type": "ephemeral"}` 挂在 system 块和最后一条历史消息上（最多 4 个断点）；
- OpenAI 兼容格式：多数自动前缀缓存（DeepSeek 默认开启），只需保证**前缀稳定**。

⚠️ **注意坑**：现在每轮都会 `inject_context_reminders`（`Common/context_reminders.py`）把**当前时间戳**追加到消息列表末尾（第 50-56 行）。这会让每轮请求的后缀都不同——如果时间戳放在断点之后影响不大，但**必须确认它不会污染前缀**。建议把动态 reminder 固定在最后一个断点之后，并考虑把时间精度降到分钟级（`%Y-%m-%d %H:%M`）来提高尾部命中率。

---

## 四、P1 架构能力（决定能做多大事）

### P1-1 工具串行执行，无子 Agent

**现状**：`SessionManage/LoopTask.py:442` `for tool_call, payload in zip(tool_calls, tool_calls_payload):` —— 顺序执行。即使模型一次返回 5 个互不依赖的 `read_file`，也排队跑。子 Agent 完全不存在。

**建议**（分两步）：
1. **先并行化工具调用**：把 `__execute_tools` 的 for 循环改造成线程池。需要保守处理：写工具（`MUTATE_TOOLS`）保持串行；只读工具（read/grep/glob/list_dir/web_fetch）并行；`ask_user_question` 必须串行。注意 `History_append` 的**消息顺序必须按原始 tool_calls 顺序回填**，否则会破坏 tool_call/tool 消息的配对不变量（`ContextManager.strip_orphan_tool_messages` 依赖这一点）。
2. **再考虑 Subagent**：把 `LoopTask` 抽象成可嵌套的执行单元，子任务跑独立 `LoopTask` 实例，只把最终摘要回传给父上下文。这对"大仓库探索"这类任务收益最大。

### P1-2 无 Plan Mode

**现状**：只有 `todo_write`（`Tools/todo_write.py`，130 行），且是边做边写。斜杠命令只有 `/clear /compact /undo /role /mcp /model /mode /skill /image /timer /help`（`SessionManage/SessionControl.py:730-762`），**没有 `/plan`**。

**影响**：Plan Mode 是 Claude Code 被提及最多的差异化特性——先看计划再动手，避免"在错误方向上改了 20 个文件"。Octopus 现在只能靠提示词里"先拆解需求"的软约束。

**建议**：实现成本其实很低，因为**已有的 `ask` 模式就是只读模式的雏形**（`LoopTask.py:787` `effective_tools = self.__tool_definitions if current_mode != "ask" else None`）。加一个 `plan` 模式：
- 工具集替换为只读子集（read_file / grep_search / glob_search / list_dir / web_fetch / git_ops 的 status/diff/log / ask_user_question）；
- 循环强制要求模型输出结构化计划（文件清单 + 步骤 + 风险）；
- 用户批准后切回原模式，计划文本注入为 system 消息作为执行约束。

### P1-3 无项目级指令文件

**现状**：只有全局 `System/*.md` 三个角色文件（`system_prompt.md` / `Role_CodeAgent.md` / `Simple.md`），通过 `/role` 切换。全仓库搜索 `CLAUDE.md|AGENTS.md` **零命中**（唯一匹配在 `Doc/websearch_refactor_research_2026-07.md` 里是另一回事）。

**影响**：这是多项目用户的硬伤。每个项目的约定（构建命令、禁止事项、目录结构）现在只能靠 `memory_store` 手工维护，或者每次重新说一遍。Claude Code 的 CLAUDE.md 是层级加载（全局 → 项目 → 子目录）+ `@path` import。

**建议**：在 `_build_system_prompt_with_skills`（`SessionManage/SessionControl.py:218`）之前插入项目指令加载：
```
Common/project_instructions.py
  - collect_project_instructions(cwd) -> str
    # 从 cwd 向上遍历到磁盘根，收集 OCTOPUS.md（兼容读 AGENTS.md）
    # 子目录级覆盖父目录级，越靠近 cwd 优先级越高
    # 支持 @relative/path 内联导入
    # 单个文件上限（如 8k 字符）+ 总量上限，超出截断并提示
```
注入位置：**与 skills 块并列、在 role prompt 之后**，作为独立的 `<project-instructions>` 块。同时要计入 `ContextManager` 的 token 预算。

### P1-4 技能仅元数据常驻，无渐进式披露

**现状**：`Skill/SkillsManager/SkillScan.py` 的 `GetSkillsPromptText()` 把全部 16 个技能的 `name + description + 绝对路径` **无条件**拼进 system prompt，注释里明说"无条件注入……不再依赖关键词触发"。

**问题**：
1. 技能越多，system prompt 越长（现在 16 个，还有 `Skill/SkillGenerator` 会持续造新的），且这些 token **每轮全量重发**（叠加 P0-4 无缓存）；
2. 模型只知道技能"是什么"，不知道"怎么用"——正文在 SKILL.md 里，得自己 `read_file` 去读，等于多一轮工具调用；
3. description 质量参差，有的写成触发词列表（CDiskCleaner），有的只有一句（SkillGenerator 的 description 就是 "SkillGenerator 技能"）。

**建议**：改三层渐进披露，与 Claude Code 的 Skill 机制对齐：
- **L1 常驻**：frontmatter 的 name + description（保持现状，但要收紧 description 长度）；
- **L2 按需**：模型判断需要时 `read_file` 读 SKILL.md 正文（现在已支持，只是没在提示词里明确引导）；
- **L3 资源**：技能目录下的 `scripts/`、`references/` 按需加载。
- 另外：把已有 `/skill` 命令做成"显式挂载"——`/skill <name>` 把该技能正文直接注入上下文，绕过模型判断。

---

## 五、P2 体验与工程化

### P2-1 无流式输出
`LLM/LLM_Com.py:300` `"stream": False` 硬编码。长任务期间 UI 只能干等整轮返回。建议改 `stream=True` 并解析 SSE，通过现有 `aup.TextMessageContent` 协议增量推给 UI（`UACom/AG_UI_protocol.py` 已有 `ToolCallProgress` 的流式 delta 先例，可直接复用同套模式）。

### P2-2 无改动 diff 预览
`edit_file` / `multi_edit_file` / `apply_patch` 直接落盘，UI 展示的只是工具调用参数。虽然 `SessionManage/FileCheckpoint.py` 提供了 `undo_last_step` / `undo_last_run` 兜底，但用户看不到"到底改了什么"。建议在 `capture_before_mutation` 已有快照的基础上，落盘前生成 unified diff 推给 UI 渲染。

### P2-3 无 headless / CI 模式
`main.py:20-28` 无条件播启动动画 + 起 UI 子进程 + 起 Agent 子进程。无法 `octopus -p "任务"` 挂 CI。建议加 `--headless` / `-p` 参数：跳过 `boot_animation` 与 `UI_display` 进程，Agent 主循环跑在当前进程，结果打到 stdout。

### P2-4 无会话分叉
`/undo` 是破坏性的（回退即丢弃）。Claude Code 支持从历史轮次分叉出一条新会话试不同方案。建议：`SessionStorage` 已按 `run_id` 归档工具结果（`save_tool_result`），在此基础上支持"从某轮创建分支会话"。

### P2-5 无 token / 成本预算护栏
`add_session_token_usage` 只做统计上报，没有预算上限。建议：`config.json` 加 `budget.max_tokens_per_session` / `max_cost_per_session`，在 `LoopTask` 每轮检查，接近阈值时先告警、超限则停止并要求用户确认。

### P2-6 无统一可插拔搜索抽象
现在是两个硬编码工具：`bing_search`（`Tools/bing_search_tool.py`）+ `github_search`。建议抽象成 `search_web` 单一工具 + provider 注册表（bing / exa / tavily / google），按可用性自动降级。注意 `System/system_prompt.md` 里硬编码了"必须用 exa MCP"——这条也应该改成配置驱动。

---

## 六、需要保持的差异化优势（别在追赶中丢掉）

1. **`create_timer` 定时主动唤醒**（`Tools/create_timer.py`，163 行）——对应 Claude Code 的 `/loop`，但更灵活（Agent 可自主注册唤醒）。这是"Agent 主动行为"的雏形，值得继续投入。
2. **桌面办公工具链** —— `send_notification`（Windows Toast）、`take_screenshot` + 视觉自动注入、`ocr_image`、`convert_document`（PDF/Word/PPT/MD 互转）、`spreadsheet`（Excel 读写）。Claude Code 和 Codex 都没有这类能力，是 Octopus 的真实护城河。
3. **分层上下文压缩 + readback 召回**（`SessionManage/ContextManager.py`，707 行）—— 分段归档、关键词/实体打分召回早期原文、软/硬/目标三档阈值，比"超阈值就整体摘要"更精细。
4. **`/undo step` 细粒度回退**（`SessionManage/FileCheckpoint.py`）—— 比 Claude Code 的 checkpoint rewind 粒度更细，且对 `OPAQUE_TOOLS`（bash/python_exec 等）明确标注"无法自动回退"，这个诚实设计很好。
5. **工具调用健壮性细节** —— `__sanitize_tool_calls_payload`（非法 arguments 兜底）、`strip_orphan_tool_messages`（半截 turn 清理）、`reasoning_effort` 400 自愈重试（`LLM/LLM_Com.py:356-380`）。这些是真实踩坑后的产物，质量很高。

---

## 七、建议实施路线

| 批次 | 内容 | 预估改动量 | 收益 |
|------|------|-----------|------|
| 第一批 | P0-2 轮数/预算熔断 + P0-4 Prompt Caching | 小（LoopTask 加计数 + LLM_Com 加断点） | 直接省钱 + 防失控 |
| 第二批 | P0-1 命令分级拦截 + P1-2 Plan Mode | 中（bash_cmd 黑名单 + 复用 ask 模式） | 安全底线 + 主流体验对齐 |
| 第三批 | P0-3 Hooks 系统 + P1-3 项目指令文件 | 中（新增 2 个模块） | 可扩展性质变 |
| 第四批 | P1-1 工具并行化 + P2-1 流式输出 | 中（线程池 + SSE 解析） | 体感提升最明显 |
| 第五批 | P1-4 技能渐进披露 + P2 其余 | 中到大 | 长期可维护性 |

**如果只做一件事**：先做 P0-2（轮数熔断）。它代码量最小（十几行），但防的是"一觉醒来发现烧了几百块"这种最痛的事故。

**如果只做两件事**：加 P0-4（Prompt Caching）。29 个工具定义在长任务里每轮重发，这部分是纯粹的重复计费。
