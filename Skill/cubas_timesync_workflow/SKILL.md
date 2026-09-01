---
name: cubas_timesync_workflow
description: Extract AUTOSAR StbM / CanTSyn TimeSync parameters from requirement documents (PDF/Word/email) into an Excel, then (as a separate action) apply the confirmed parameters into an ECUC ARXML. Use when the user mentions timesync, stbm, cantsyn, 时间同步, time sync, can 时间同步, 时基管理, time base, StbM 参数提取, TimeSync 需求.
---

# TimeSync / CanTSyn 工作流

这是一个 **两阶段** 工作流：

1. **extract** — 把需求文档里的参数抽取成参数 Excel（只出 Excel）
2. **apply** — 把 Excel 里的参数应用到目标 ARXML，产出与源同名的修改版 ARXML（写到 `<project>/Output/cubas_timesync_workflow/`，不会覆盖 `Input/` 的源文件）

两阶段之间留给用户**审阅 Excel / 手工修正**的机会。

## 触发词到动作的映射

| 用户说的话 | 执行动作 | 产出 |
|---|---|---|
| "提取 Stbm 参数" / "extract"  | 只跑 extract | 1 个参数 Excel |
| "提取 CanTSyn 参数" | 只跑 extract（cantsyn 模式） | 1 个参数 Excel |
| "生成 ARXML" / "生成 StbM ARXML" / "生成 CanTSyn ARXML" / "应用参数" / "apply" | 只跑 apply（**不碰 PDF**，从已有参数 Excel 读） | 1 个修改版 ARXML（`Output/cubas_timesync_workflow/<源名>.arxml`，与源同名，不带 `_new` 后缀） |
| "**一键**生成 StbM ARXML" / "从需求生成 ARXML" / "提取并应用" / "一次性出 ARXML" | extract + apply 合并 | 3 个文件 |
| "生成 BSW 代码" / "codegen" | 跑 codegen | 修改版 ARXML 覆盖 PVER 内原 ARXML + AEEE Pro 代码生成 |

**消歧义硬规则**（重要）：

- 用户话里**没有**"一键 / 从需求 / 提取并应用 / 一次性"这几个关键词时，"生成 ARXML" 必须按**纯 apply** 处理 —— 去找已有参数 Excel，**不要问 PDF 页码、不要跑 extract**。
- 只有用户显式说出"一键 / 从需求 / 提取并应用"等意图时，才走第 5 节合并分支、才需要问 PDF 页码。
- 若纯 apply 路径上找不到参数 Excel，反问用户"找不到 `<Module>` 的参数 Excel，是否需要先从需求文档提取？"—— 由用户决定是否升级到合并分支，**不要擅自跑 extract**。

**页码范围由 §1 的前端气泡收集**（每个 PDF 一个独立输入框，留空 = 全文），LLM **不要在对话里反问页码**。

## 工作流

### 1. 定位输入文档（统一走 FileSelector 气泡）

**【最高优先级 / 不可绕过】** 无论项目 Input/ 里有几份文档，只要用户没在原话里给完整路径，**第一步就直接发 tool_call 且省略 `--input`** —— 脚本会扫 Input/ 下的支持文档（`.pdf .docx .doc .eml .msg .txt .md`），统一返回 `needs_selection + available_files`，前端会自动弹两步气泡：

| 步骤 | 气泡内容 | 用户操作 |
|---|---|---|
| Step 1 | 候选文件列表 + 复选框 | 勾选 1~N 个文件，点"下一步" |
| Step 2（仅当勾了 PDF 才出现） | 每个 PDF 一个页码输入框 | 留空 = 全文，或填 `1-50` / `10-30,60-80` |

| 候选数 | 脚本行为 | 你（LLM）需要做什么 |
|---|---|---|
| 0 | 返回 `needs_input` + `[ACTION REQUIRED]` 红色失败卡 | 把消息原文转给用户让他上传文档 |
| ≥ 1 | 返回 `needs_selection + available_files`，前端**自动弹气泡** | **什么都不做**，等用户从气泡提交后会自动收到带 `--input "a.pdf[1-50],b.docx"` 的新 user message，再重发 tool_call |

- **严禁**：① 自己在 LLM 这边按 system prompt 文件清单挑文件名；② 在对话里列编号让用户打字回选；③ 在对话里反问"需求集中在哪些页"——所有这些都已经被 FileSelector 气泡覆盖（NOTES.md §19 文件名 hallucination + §21 统一气泡决策）。
- 只有用户**主动给了完整路径**（"用 D:\\xxx\\req.pdf 提取"）才在 tool_call 直接传 `--input <path>`，跳过气泡。
- 看到 `needs_selection: true` 时**不要**立即重发 tool_call，等下一条 user message 自带选好的 `--input`。

**【最高优先级硬规则 — FileSelector 提交后】** 用户从 FileSelector 气泡提交后，前端会自动发出形如下面的 user message（自然语言版，2026-05-12 v9）：

```
📄 我选好需求文件：
  - <a.pdf[1-50]>
  - <b.docx>
timesync_extract.py --input "<a.pdf[1-50]>,<b.docx>"
```

看到这种**首行以 "📄 我选好需求文件" 开头 + 末行含 `timesync_extract.py --input "..."`** 的 user message，**完整命令模板就这一条**（直接用 user message 末行的命令，加 `--module` 即可），不能加任何东西：

```
python <skill_path>/scripts/timesync_extract.py --module <stbm|cantsyn> --input "<逗号串原样>"
```

> **【最高优先级硬规则 — `run_skill_script` timeout】（NOTES.md #33, 2026-05-14）**：调用 `timesync_extract.py` 时，`run_skill_script` tool_call **必须**显式传 `timeout=900`（秒）。SARA framework 默认 120s、LLM 一般习惯传 300s 都不够 —— extract 涉及多文档 LLM 调用，单文档 ~2 分钟，2 份需求文档并行也要 ~2-3 分钟，留 15 分钟 buffer 才稳。**实测 2026-05-14 用户截图就是 timeout=300s 在 baseline pick 之后被 SARA 强杀的**（log 里 `[ACTION REQUIRED] 检测到 N 个参数冲突` 永远不会到达 → 气泡永远不弹）。

逐项硬规则：

1. **必须**立即发上述 tool_call **+ `timeout=900`**。`module` 从 chat history 里最早那条用户原话推断：含 stbm/时基管理 → stbm；含 cantsyn/CAN 时间同步 → cantsyn；都没有 → 让脚本 `_infer_module` 兜底（即可省略 `--module`）。
2. **严禁**自作主张追加任何 baseline/apply 相关 flag（NOTES.md #27 part 3 实测惨痛教训）：
   - ❌ `--baseline-arxml <auto-detect path>` — 哪怕你"知道"项目里有 `Input/<Module>_EcucValues.arxml`，也**不要传**。脚本自己会扫，扫完会弹气泡让用户确认（用户可能想用 `[Demo]` 模板、或别的 ARXML、或不要 baseline diff，自由度全在用户）。
   - ❌ `--no-baseline` — 哪怕用户说"我不需要 baseline"也别在这一步加，让用户**通过气泡按钮明确选择**"不要 baseline diff"那个候选项。这是为了让"取消 baseline"这件事在 UI 留下可见痕迹，避免用户事后困惑"为什么 Excel 没 diff 列"。
   - ❌ `--apply-arxml <path>` / `--output-dir <path>` / `--pages <range>` / `--llm-config` 等其它 flag —— 都不要在这一步带。`--pages` 已经嵌进 `--input` 字符串里了（`file.pdf[1-50]` 语法），其它 flag 都是 §3 直接调用场景的，不属于"FileSelector 提交后"链路。
3. **严禁**额外吐出任何 `needs_confirm` / `is_complete` / 询问"是否生成 ARXML"的 assistant 消息或伪 tool_call —— extract 阶段**不存在** apply confirm 这种东西，那是 §4 apply 完成后才出现的气泡，extract 阶段冒出来一定是 LLM 幻觉（NOTES.md #27 part 1）。
4. **严禁**调 `timesync_apply.py` —— 用户只是选好了需求文档，离 apply 还差至少两个气泡（baseline 选择 + 可能的冲突解决），不要抢跑。
5. extract 后续会自动弹 baseline 气泡（§3.2）和（可选）冲突气泡（§3.1），按各自的硬规则处理即可。

### 2. 页码范围（已下沉到气泡，LLM 不再反问）

页码不再由 LLM 在对话里问 —— FileSelector 气泡 step=pages 阶段会**为每个勾选的"分页文档"渲染一个独立输入框**（PDF 和 Word DOCX/DOC），留空 = 全文，填 `1-50` / `10-30,60-80` = 限定范围。用户提交后页码以 `file.pdf[1-50]` / `file.docx[10-30]` 语法**嵌入在 `--input` 里**自动到达 LLM，**不要**再加 `--pages` 参数（除非用户在原话里就明确给了页码且跳过了气泡）。

支持的页码值：`N`、`N-M`、`N-M,X-Y`（逗号分隔多段）。

| 文件类型 | 气泡显示输入框 | 页码语义 | 准确度 |
|---|---|---|---|
| PDF | ✓ | pdfplumber 物理 page | 100% |
| DOCX / DOC | ✓ | Word 的 `lastRenderedPageBreak` 标签 + 用户硬分页符 | 近似（**可能偏 1-2 页**，取决于上次 Word 保存时的字体/页面尺寸；LibreOffice/pandoc 导出的文件可能完全没标记 → 自动退化为全文解析并打 warning）|
| EML / MSG / TXT / MD | ✗ | 无"页"概念 | N/A，气泡不显示输入框，全文解析 |

### 3. 提取参数(extract — 只出 Excel)

```
python <skill_path>/scripts/timesync_extract.py \
    --module <stbm|cantsyn> \
    [--input <需求文档路径>] \
    [--pages <页码范围>] \
    [--output-dir <输出目录>] \
    [--baseline-arxml <ARXML 路径> | --no-baseline]
```

- `--module` 必须显式传：只有用户明确说 "CAN 时间同步 / cantsyn" 时用 `cantsyn`，否则用 `stbm`。
- `--input` **可省略**（推荐）—— 让脚本扫 Input/ 智能分流（见 §1）。要显式传时，**单文件**写绝对路径，**多文件**用逗号分隔（跟前端 FileSelector 提交格式一致）：
  ```
  --input file.pdf                                # 单文件
  --input file.pdf[1-50]                          # 单文件 + 嵌入页码
  --input "a.pdf[1-50],b.docx,c.eml"              # 多文件，每个文件独立 LLM extract
                                                  # 后合并到一份 Excel
  ```
- `--pages` **几乎用不到**。气泡 step=pages 已经把每个 PDF 的页码以 `file.pdf[1-50]` 嵌入 `--input`，到达 LLM 时已经是完整命令。**仅当**用户在原话里就明确给了页码并跳过了气泡（即给了完整 `--input` 路径）时，才考虑加 `--pages`。常规气泡流程下加 `--pages` 不会出错，但是冗余信号，请避免。
- 兼容语法：也接受路径里嵌入 `file.pdf[1-50]`，两种写法等价（`[range]` 优先于 `--pages`）。
- 产出：参数 Excel 一份，落在 `<skill_path>/scripts/TimeSync/output/` 下，SARA 框架会自动镜像到 `<project>/Output/cubas_timesync_workflow/`。**多文件情况下也只产 1 份 Excel**（合并后输出），文件名沿用 `<OEM>_<Model>_<Module>_<时间戳>.xlsx`。
- **多文件合并语义**：每个文件独立跑 LLM extract → **永远生成 per-file 临时 Excel**（让用户能对比每份提取结果）→ 检测 (TimeBase/Domain, 容器, 参数) 三元组冲突 → 有冲突弹气泡让用户逐个选（§3.1）→ 合并 → **default 桶非空且 module=cantsyn 时弹 domain mapping 气泡**（§3.3）→ 写最终 Excel。`requirements` 行不去重。
- **本阶段不碰 ARXML**，不要在对话里承诺已经生成了 ARXML。
- **diff 高亮 + baseline 选择气泡**（默认开启）：脚本会自动弹气泡让用户从候选 ARXML 里选一个作 baseline diff 比对。详见 §3.2 "baseline 选择"。可用 `--baseline-arxml <路径>` 直接指定（跳过气泡），或 `--no-baseline` 完全关闭对比。

**完整 extract 流水线（NOTES.md #28 part 2 重排，2026-05-11）**：

```
1. FileSelector       (§1)         — 选需求文件 + 页码
2. baseline picker    (§3.2)       — 选 baseline ARXML
3. LLM extract                     — per-file 跑 + 永远生成 tmp Excel
4. conflict pick      (§3.1, opt)  — 检测到冲突才弹，逐个解决
5. domain pick        (§3.3, opt)  — default 桶非空 + cantsyn 才弹
6. 最终 Excel 写盘 + tmp 清理
```

**关键设计**：domain pick 故意放在 LLM extract **之后**——这样用户能看完所有冲突 + 临时 Excel 后再决定 default 参数应用到哪些 domain。跟旧版"baseline → domain → extract"的反向顺序相比，新顺序避免了"先决定容器再看数据"的反直觉问题，并能立刻暴露"某文件 LLM 漏读"这种隐藏失败（用户对比 per-file tmp Excel 即可发现）。
- **严禁幻想参数名**：脚本**只接受**上面列出的 flag（`--module` / `--input` / `--pages` / `--output-dir` / `--llm-config` / `--apply-arxml` / `--apply-output` / `--baseline-arxml` / `--no-baseline` / `--resolution-id` / `--pick` / `--picks` / `--baseline-pick-id` / `--baseline-pick` / `--domain-pick-id` / `--domain-pick`）。**禁止**发明 `--requirement` / `--doc` / `--document` / `--file` / `--output`（单数，没 `-dir`）等同义词——这些会触发 argparse 兜底转换，但每一次容错都掩盖了一次"违反 SKILL.md"，不是设计预期。请严格按上面命令模板写。

#### 3.1 冲突解决（多文件 extract 专用，**bulk 模式**）

**触发场景**：用户多选 ≥2 份需求文档时，脚本会按 (TimeBase/Domain 名, 容器, 参数名) 三元组比对 LLM 提取出的值。任一三元组在 ≥2 份文档里被提取出**不同非空值**就算冲突。

**bulk 模式（NOTES.md #28 part 5，2026-05-12 默认）**：检测到 N 个冲突时，**第一次 tool_call** 返回 `success=true + needs_confirm=true + conflict_resolution={sid, conflicts, tmp_files, per_file_jsons, ...}` payload。`conflicts` 字段含**全部 N 个冲突的 button-group 描述**，前端 `BulkConflictPicker` 组件**一次性渲染所有冲突 + 每个冲突的 N 候选** + 默认勾选最后一份文档的值（last-wins 一致）+ "全部用 fileN" / "全部跳过" 快捷按钮 + "一键确定" 按钮。**LLM 什么都不做**，等用户全选完一次性提交，前端会自动发出**特殊格式的 user message**：

```
✅ N 个冲突已选好
timesync_extract.py --resolution-id=<sid> --picks="<csv>"
```

**【最高优先级硬规则】** 看到 user message **首行 "✅ N 个冲突已选好" 或 "⏭️ 全部冲突跳过" + 末行含 `--resolution-id` + `--picks`** —— **立即**复制 user message 末行的命令作为 tool_call：
```
python <skill_path>/scripts/timesync_extract.py --resolution-id <sid> --picks "<csv>"
```
其它 flag（`--module` / `--input` 等）**全部不要传**——脚本会从 `<system_temp>/timesync_<sid>/conflict_state.json` 里把所有上下文读回来。注意 `--picks` 的值要**带引号**（含逗号或负数会被 shell 拆词或当成 flag）。

`--picks` CSV 元素（按冲突检测顺序，1 个 conflict 对应 1 个 token）：
- `0`/`1`/`...` = 选第 N 个文件的值（对应候选 file_idx）
- `-1` = 跳过这个冲突，用 last-wins（默认行为）
- 空 token / 缺漏 = 等价 `-1`（防呆，防 LLM 拼错 csv）
- 长度不匹配 conflicts 数量 → 多余的 token 忽略 + warning，缺漏的 token 默认 `-1`

如果 sid 已过期（脚本返回 `无法加载冲突解决会话`）：转告用户重新发起 extract。

**临时对比文件**：`<system_temp>/timesync_<sid>/req<i>_<filename>.xlsx` + per-file JSON 在项目 Output dir 下（`<prefix>_CanTSyn_<ts>_req<i>_<stem>.json`，永久保留 — NOTES.md #28 part 3）。会话进行中用户可以打开 tmp Excel / per-file JSON 对比参数细节。

**遗留单步模式（仍可用作 fallback）**：旧 `[CONFLICT_RESOLVE sid=... pick=<int>]` 协议 + `--resolution-id <sid> --pick <N>` 仍工作，但每个冲突一个 round-trip，慢。优先用 bulk 模式。`conflict_resolution.choices`（旧 schema 字段）跟新 `conflicts` 字段同时被后端 emit，让旧前端 graceful degrade。

#### 3.2 baseline ARXML 选择（每次 extract 都会弹）

**触发场景**：用户没传 `--baseline-arxml` / `--no-baseline` 时，脚本在跑 LLM 之前会**先弹一个 baseline 选择气泡**让用户确认用哪份 ARXML 做 diff 比对。气泡候选包含 4 类：

| 类别 | 来源 | 示例 |
|---|---|---|
| 自动识别（推荐） | `<project>/Input/<Module>_EcucValues.arxml` | `StbM_EcucValues.arxml` |
| 项目其它 ARXML | `<project>/Input/*<module>*.arxml`（fuzzy 文件名匹配） | `StbM_EcucValues_v3.arxml`, `MyECU_StbM_baseline.arxml` |
| `[Demo]` 内置模板 | `skills/cubas_timesync_workflow/template/EcucValues_<Module>_Template.arxml` | 给"项目里没 baseline"的同事兜底 |
| 不要 baseline diff | （无路径） | 等价 `--no-baseline`，产出 5 列简版 Excel |

**第一次 tool_call** 返回 `success=true + needs_confirm=true + baseline_pick={sid, choices, default_index}` payload，前端**自动弹气泡**。**LLM 什么都不做**，等用户点按钮，前端会自动发出特殊格式的 user message：

```
✅ baseline 选好：候选 N
timesync_extract.py --baseline-pick-id=<sid> --baseline-pick=<N>
```

**【最高优先级硬规则】** 看到 user message **首行 "✅ baseline 选好：候选 N" + 末行含 `--baseline-pick-id` + `--baseline-pick`** —— **立即**复制 user message 末行的命令作为 tool_call **+ `timeout=900`**（NOTES.md #33：baseline pick 之后真跑 LLM extract，是整个流程最重的一步，必须 15 分钟 buffer）：
```
python <skill_path>/scripts/timesync_extract.py --baseline-pick-id <sid> --baseline-pick <N>
```
其它 flag（`--module` / `--input` / `--baseline-arxml` 等）**全部不要传**——脚本会从 `<system_temp>/timesync_baseline_<sid>/baseline_state.json` 里把所有原始参数读回来。重复传会让 argparse 报错或者错误地丢掉用户的选择。

如果 sid 已过期（脚本返回 `无法加载 baseline 选择会话`）：转告用户重新发起 extract。

**用户跳过气泡的方法**：
- `--baseline-arxml <绝对路径>` 直接指定 → 不弹气泡，按指定路径走
- `--no-baseline` → 不弹气泡，跳过 diff（产出 5 列简版 Excel）

**与冲突解决（§3.1）/ domain mapping（§3.3）的关系**：baseline 气泡先于 LLM extract；冲突 + domain 气泡都在 LLM extract **之后**（NOTES.md #28 part 2 重排）。一次完整的多文件 CanTSyn extract 最多 4-N 段对话：① FileSelector 选文件 → ② baseline 选 ARXML → ③（可选 N 次）解决 N 个参数冲突 → ④（可选）domain mapping → ⑤ 最终 Excel。conflict + domain 共享同一 sid + 同一 tmp dir（`%TEMP%/timesync_<sid>/`），cleanup 在 step ⑤ 一次性删整个目录。

#### 3.3 domain mapping 选择（CanTSyn extract 专用）

**触发场景**：CanTSyn extract（不影响 StbM）在 **LLM 提取完成 + 冲突全部解决** 之后才弹（NOTES.md #28 part 2，2026-05-11 流程重排）。原因：需求文档**永远**不会指定 ECUC TimeDomain 归属（行业惯例：业务规则只描述"心跳 100ms"等，不会说"应用到 Domain ID 几"），所以 LLM 把所有"无 domain 归属"参数标 `TimeDomain='default'`。气泡让用户决定 default 参数应用到 baseline ARXML 里哪些真实 domain（默认全选 = 等同当前广播行为，保持向后兼容）。

**触发条件**（必须全部满足）：
- `module == "cantsyn"`（StbM 不弹，MVP 范围）
- 合并后的 `time_domains["default"]` 桶**非空**（有要 mapping 的参数才问；空桶直接跳过气泡）
- 用户没在 first-call 直接传 `--domain-pick` 跳过气泡

气泡候选来自 baseline ARXML 的 `CanTSynGlobalTimeDomain` 容器扫描（每个候选含 SHORT-NAME + `CanTSynGlobalTimeDomainId`）：

| 选项 | 用途 |
|---|---|
| 复选框（baseline domain） | 钩选哪些真实 domain 接收 default 参数；默认全选 |
| 全选/全不选 | 一键切换 |
| 手动追加输入框 | 填 baseline 没列的 domain 名（适用于 `--no-baseline` 或 Demo template 不全） |
| 跳过映射 | default 行原样保留，apply 时仍走旧广播兜底 |

**第一次 tool_call** 返回 `success=true + needs_confirm=true + domain_pick={sid, choices, default_all_checked, allow_manual, baseline_arxml}` payload，前端**自动弹 DomainPicker 气泡**（`ChatPanel.js` 中 `role: "domain-picker"` 分支，**不是** `ConfirmGenerate`）。**LLM 什么都不做**，等用户提交后前端会发出特殊格式的 user message：

```
✅ TimeDomain 选好：<具体名> / 全选 / 跳过映射
timesync_extract.py --domain-pick-id=<sid> --domain-pick="<csv>"
```

`pick` 字符串语义：

| 值 | 行为 |
|---|---|
| `*` | 全选（前端用户钩满 baseline 候选 + 没手填时自动用此 sentinel）→ 等同旧广播 |
| `""` | 空串（用户点"跳过映射"按钮）→ default 行不展开，apply 时旧广播兜底 |
| `name1,name2,name3` | 仅展开到这些 domain 名（baseline 没列的名也可，apply 端遇到陌生名仍会广播兜底） |

**【最高优先级硬规则】** 看到 user message **首行 "✅ TimeDomain ..." 或 "⏭️ 跳过 domain 映射" + 末行含 `--domain-pick-id` + `--domain-pick`** —— **立即**复制 user message 末行的命令作为 tool_call：
```
python <skill_path>/scripts/timesync_extract.py --domain-pick-id <sid> --domain-pick "<csv>"
```
其它 flag（`--module` / `--input` / `--baseline-arxml` / `--no-baseline` / `--apply-arxml` 等）**全部不要传**——脚本会从 `<system_temp>/timesync_domain_<sid>/domain_state.json` 里把所有上下文读回来。注意 `--domain-pick` 的值要**带引号**（含逗号或 `*` 时 shell 否则会拆词或展开）。

如果 sid 已过期（脚本返回 `无法加载 domain 选择会话`）：转告用户重新发起 extract。

**用户跳过气泡的方法**（first-call 时显式传）：
- `--domain-pick "*"` → 全选所有 baseline domain（等同旧广播）
- `--domain-pick ""` → 跳过映射（default 行原样保留）
- `--domain-pick "name1,name2"` → 仅展开到指定 domain

只要在第一次 tool_call 就带了 `--domain-pick`，气泡就不弹。

**不影响 StbM**：MVP 范围只支持 CanTSyn。StbM extract 走旧路径（不弹气泡），未来扩展时此节会同步更新。

#### 3.4 改提取参数（chat 自然语言）

**触发场景**：extract 完成后用户在 chat 里用自然语言说"把 Domain_RFC 的 TxPeriod 改成 0.2"或"修改 CanTSynMainFunctionPeriod 为 0.005"等。脚本会找到当前最新生成的 Excel，备份后改对应单元格，再 chat 报告 diff。

**触发词**：用户消息含以下任一关键字 → 走改参数流程，**不要重新跑 extract**：
- "改 ... 为 ..." / "把 ... 改成 ..." / "修改 ... 为 ..."
- "调整参数 ..." / "modify ..."
- "Excel 里 ... 不对" / "把 ... 设为 ..."
- 用户说参数名 + 新值（含 `=` 或"成 / 为 / 改"等关键字）

**命令模板**：

```
python <skill_path>/scripts/timesync_modify.py \
    --module <stbm|cantsyn> \
    --changes "<TimeDomain.Container.Param=Value;...>" \
    [--excel <绝对路径>]      # 不传则自动找最新 Excel（推荐）
    [--no-backup]             # 默认会备份；99% 场景不用加
```

`--changes` 字符串语法（用 `;` 分隔多条；每条 1/2/3 段灵活）：
- **3 段**（最精确）：`Domain_RFC.CanTSynGlobalTimeMaster.CanTSynGlobalTimeTxPeriod=0.2`
- **2 段**：`CanTSynGeneral.CanTSynMainFunctionPeriod=0.005`
- **1 段**（fuzzy）：`CanTSynGlobalTimeTxPeriod=0.2`（脚本自动找域+容器）
- **多条**：`Domain_RFC.CanTSynGlobalTimeMaster.TxPeriod=0.2;Domain_RRR.CanTSynGlobalTimeMaster.TxPeriod=0.5`

**返回的 envelope 字段**：
- `success=true + applied: [{domain, container, param, old_value, new_value, row}, ...]` → 已改 N 项
- `success=false + needs_disambiguation=true + ambiguous: [...]` → 1 段 fuzzy 多匹配，把 `error` 字段（含候选列表）转告用户让其用 3 段精确指定
- `success=false + errors: [{change, param, reason}, ...]` → 找不到参数 / 解析失败

**汇报规则**：
- 用 `summary_line` 原文（"✓ 已修改 N 项: ..."）作第一行
- 列出 `applied` 里每条 `<domain>.<param>: <old>→<new>`（多于 5 条时折叠）
- 提醒备份位置 `backup` 字段，错了能 rollback
- **千万不要**自己跑 timesync_extract.py 重新提取——modify 是直接改 Excel，不需要 LLM 重跑

**关键约束**：
1. modify 操作 **不动 ARXML**，只改 Excel。需要 ARXML 落地走 §4 apply。
2. modify **同步更新** Parameters sheet **+** 对应 nested 预览 sheet（global 参数 → `1_General`；domain 参数 → `<idx>_<TimeDomain>`）。返回的 envelope `applied[i].synced_to` 字段告诉调用方实际同步到哪个 nested sheet（`null` = 未找到对应 nested sheet，仅 Parameters 改了，UI 应提醒用户）。
3. 备份文件名 `<original>.bak.<ts>.xlsx` 累积，多次 modify 不互覆盖。
4. **MVP 仅 CanTSyn**：传 `--module stbm` 也接受但 StbM Excel 还没经过同样测试，可能边界 case 没覆盖；用户报问题再适配。

#### needs_module 失败的自动重试规则

脚本返回 `success=false` + `needs_module: true` + ACTION REQUIRED 消息时，**先看用户最初消息里有没有明确的模块关键字**：

| 用户原话含 | 自动重试时加 |
|---|---|
| "stbm" / "STBM" / "stbm 参数" / "时基管理" | `--module stbm` |
| "cantsyn" / "CanTSyn" / "can 时间同步" / "can 时间" | `--module cantsyn` |

**自动加 `--module <推断值>` 重新发起 tool_call，不要再问用户**。只有当用户原话**真的没提模块**（如纯 "提取参数"）才把 ACTION REQUIRED 消息转给用户。

同理 `needs_input` 失败：如果项目 Input 目录下只有一个候选 PDF/Word，自动用它重试；多个候选才反问。

脚本 stdout 末尾打印 JSON 摘要：`{success, module, params_excel, output_dir, output_files, applied: false, ...}`。

### 4. 应用参数(apply — 出 ARXML)

**默认调用(推荐，99% 场景用这个)**：

```
python <skill_path>/scripts/timesync_apply.py --module <stbm|cantsyn>
```

**只传 `--module` 即可**。脚本会自动：
- 从 `$SARA_PROJECT_OUTPUT_DIR/cubas_timesync_workflow/` 找最新的 `*_<Module>_*.xlsx` 作为 `--params`
- 从 `$SARA_PROJECT_INPUT_DIR/` 找 `<Module>_EcucValues.arxml` 作为 `--arxml`
- 找不到时返回 `success=true` + `needs_params` / `needs_arxml` + `[ACTION REQUIRED]` 消息，LLM 把消息转述给用户即可

**严禁幻想参数**：脚本**只支持** `--module` / `--params` / `--arxml` / `--output` 这 4 个参数（外加标准 `-h`）。**禁止**发明 `--list-params` / `--auto` / `--detect` / `--scan` 之类不存在的 flag，argparse 会直接拒绝报错。

**完整调用**（仅当用户显式给了 Excel / ARXML 路径时用）：

```
python <skill_path>/scripts/timesync_apply.py \
    --module <stbm|cantsyn> \
    --params <参数 Excel 绝对路径> \
    --arxml <目标 ARXML 绝对路径> \
    [--output <输出 ARXML>]
```

产出：`<project>/Output/cubas_timesync_workflow/<源 ARXML 文件名>.arxml`（与源 ARXML 同名，不再加 `_new` 后缀；写到 Output 目录所以不会覆盖 `Input/` 的源 ARXML — NOTES.md #38）。apply 不再写 `_changes.xlsx` 旁车 — 同样的 changes 列表已经通过 stdout JSON 的 `details` 字段返回，且对话里也会汇报。

多份候选 Excel / ARXML 时脚本会取最新那份；若用户不希望用最新那份，让用户显式传 `--params` / `--arxml`，不要自己猜。

**apply 结果汇报规则**：

- 使用返回 JSON 里的 `summary_line` **原文**作为第一行，不要自己重写。
- `changes=0` 是**正常**结果，表示 ARXML 当前值已经和 Excel 参数完全一致，没有要写的变更。**严禁**把 `changes=0` 解读为失败 / 脚本没找到 Excel / 需要重新提取。
- `output_files` 始终只列那一份修改版 ARXML（apply 不再写 sidecar Excel）；具体改动列表在 stdout JSON 的 `details` 字段里逐条列出。
- 具体改动逐条列在 `details` 字段，格式形如 `Container/Param = Value`，按需转述。

### 5. 一键(可选 — 用户明确要求"提取并应用"/"一次性出 ARXML"时)

在 extract 命令上加 `--apply-arxml`：

```
python <skill_path>/scripts/timesync_extract.py \
    --module <stbm|cantsyn> \
    --input <需求文档路径> \
    --apply-arxml <目标 ARXML 绝对路径>
```

2 个文件一次产出：参数 Excel + 修改版 ARXML（与源同名，写到 `Output/cubas_timesync_workflow/`）。

**只有用户明确说出"一键 / 提取并应用 / 同时生成 ARXML / 一次性"等意图时才走这条**，纯说"提取参数"必须走第 3 步只出 Excel。

### 6. 汇报结果

- 列出 `output_files` 里所有文件（SARA 框架已把它们镜像到项目 Output，返回的是项目路径）。
- extract-only 分支：只说 Excel 已生成，不要提 ARXML。
- 合并分支（`applied=true`）：列 3 个文件 + `changes_count`。

### 7. 生成 BSW 代码

#### 触发词 — 直接执行, 不要预告

用户说以下任一项 → **直接发工具调用（run_skill_script → timesync_codegen.py）**：

- "生成 stbm 代码" / "生成 cantsyn 代码" / "生成代码"
- "codegen" / "bsw 代码" / "编代码"

**严禁**在 tool_call 之前输出下面任何一种"预告性文本"：

- "好的，我将生成 StbM 的 BSW 代码" / "根据默认约定，我将使用以下参数..."
- "原始 ARXML: ..." / "Variant: CC1E (车型名)" / "现在开始执行:"
- 把即将传的参数列成表格给用户看

这些话对用户完全没价值（他自己就是发起者），只是把 turn 拖长、让他担心"是不是又卡了"。**直接发工具调用，让后端的 `tool_start` 事件来告知用户正在执行**，工具本来就会在 UI 上显示 "正在执行 timesync_codegen.py"。

唯一的例外是**默认约定找不到文件**（见"失败兜底"）—— 那时必须先反问。

#### 默认约定(一次性推断，不要和用户确认)

| 参数 | 默认值 |
|---|---|
| `--arxml`（原始，要被备份 + 替换的目标 ARXML） | **PVER 内**真实 EcucValues 路径，从 `<pver>/_metadata/mic/variants.mic` **自动解析**（见下方"`--arxml` 自动解析"）。**SARA Input 不再被任何 codegen 步骤改动** —— 它是用户的只读 baseline 快照 |
| `--modified`（新生成的） | `<project>/Output/cubas_timesync_workflow/<源 ARXML 文件名>.arxml`（与源同名，无 `_new` 后缀；canonical 缺失时自动 fallback 到 `<Module>_EcucValues_new.arxml` 旧路径以兼容老 Output 树） |
| `--project-path` | **见下方"PVER 路径 + variant 的解析规则"**，**严禁**直接用 SARA project 的 `path` |
| `--variant` | **见下方"PVER 路径 + variant 的解析规则"**，**严禁**直接用 `model` 字段（CC1E 之类），AEEE 项目里真实 variant 是 `Zeekr_CC1E` 这种带 OEM 前缀的 key |

`<StbM|CanTSyn>` 根据用户说的是 stbm 还是 cantsyn 选择。

#### `--arxml` 自动解析（NOTES.md #31, 2026-05-14）

**严禁**自己拼 `<project>/Input/<Module>_EcucValues.arxml` 当 `--arxml` —— SARA Input 是用户的**只读** baseline 快照，AEEE Pro **从来不读** SARA Input。codegen target ARXML 必须是 PVER 项目内 AEEE Pro 真正读的那一份，由脚本从 `<pver>/_metadata/mic/variants.mic` 自动解析：

| 模块 | PVER 内 canonical 文件名 | 典型路径（ZEEKR CC1E 验证过） |
|---|---|---|
| StbM | `StbM_EcucValues.arxml` | `<pver>/ecucvalue_files/cubas_Config/StbM_Cfg/cfg/base/StbM_EcucValues.arxml` |
| CanTSyn (master) | **`StbM_CanTSync_EcucValues.arxml`**（注意带 `c`，跟 SARA Input 的 `CanTSyn` 命名不同；跟 StbM 同目录） | `<pver>/ecucvalue_files/cubas_Config/StbM_Cfg/cfg/base/StbM_CanTSync_EcucValues.arxml` |

**LLM 不需要做任何路径推导** —— 省略 `--arxml`，脚本自己查 mic。返回的 envelope `arxml` 字段告诉 LLM 实际写入的是哪个 PVER 文件，`arxml_source` 字段是 `"pver_mic"`（自动解析）或 `"arg"`（用户显式 `--arxml` 覆盖）。

**只有以下场景需要显式传 `--arxml`**：
- mic 解析返回 ambiguous（同 variant 启用多份匹配的 ARXML，例如 master + slave 都有）→ envelope 会 emit `success=true + needs_paths=true` 报错并附候选列表，让用户选哪一份。
- 调试 / 测试场景，明确想写到非常规位置。

平台 99% 场景不出现以上情况；**默认行为永远是省略 `--arxml`**。

#### PVER 路径 + variant 的解析规则

`bsw_codegen.cmd` 要的 PVER 是**真正的 CUBAS/AEEE 项目目录**（含 `config/cubas/...`），**不是** SARA 的 workspace 目录；variant 也**不是**车型名（CC1E），而是 `variants.mic` 里 `[conf:...]` 段声明的真实 key（常形如 `J6E_cc1e` / `J6E_b41vs`）。

缓存文件：`<SARA_project>/.sara_timesync_config.json`，保存 `pver_path` 和 `variant` 两个字段。**严禁**猜测任一字段的默认值——尤其不要把 active project 的 `model`（CC1E）当成 `--variant` 传进去，AEEE 真实 variant 必须来自 `variants.mic`。

**流程**（只在首次需要，走一次即可）：

1. **检查缓存** — `timesync_codegen.py` 首次被调时若没显式传 `--project-path` 或 `--variant`，会从 `.sara_timesync_config.json` 读。读到两项 → 直接执行；任一项缺失 → 脚本**返回 success=true + needs_pver / needs_variant** 并带 `[ACTION REQUIRED]` 提示。
   - 识别信号：stdout 里看到 `[ACTION REQUIRED]` 开头的一行 + 尾行 JSON 有 `needs_pver: true` 或 `needs_variant: true`。
   - **不要走失败汇报**——直接把 message 里的问题转述给用户。

2. **`needs_pver` → 询问 PVER 路径**："请告诉我本项目的 CUBAS PVER 绝对路径（例：`D:\\workspace\\ZEEKR_CC1E_apl\\...\\pver\\`）。保存后以后自动用。"

3. **`needs_variant` 或 PVER 刚给 → 枚举 variant**：拿到 PVER 后**立即**调
   ```
   python <skill_path>/scripts/timesync_list_variants.py --pver <PVER>
   ```
   脚本解析 `variants.mic`，返回 `variants: [...]` + `needs_selection: true` + `available_files: [...]`。框架会渲染成可点击气泡让用户选。**不要自己猜 variant 名**（`CC1E` → 错，真实往往是 `Zeekr_CC1E` / `J6E_cc1e` 这种带前缀）。

4. **调用 codegen** — 首次，带 `--save` 一次性持久化两项：
   ```
   python <skill_path>/scripts/timesync_codegen.py \
       --project-path <用户给的 PVER> \
       --variant <用户刚选的 variant 名> \
       --save \
       --arxml ... --modified ...
   ```
   之后调用**省略 `--project-path` 和 `--variant`**，脚本从 `.sara_timesync_config.json` 自动读。

**失效处理**：缓存里的路径失效（脚本返回 `--project-path not a directory`），或 AEEE 报 `Cannot set the variant <X>`，重新走第 2-4 步并加 `--save` 覆盖。

**字段识别**：返回 JSON 的 `pver_source` / `variant_source` = `"arg"` / `"cache"`，`config_saved_to` 非空表示本轮写入了缓存，便于 LLM 判断后续对话里还要不要再问用户。

#### 调用

**常规调用(推荐，PVER + variant 都已缓存)**：

```
python <skill_path>/scripts/timesync_codegen.py --module <stbm|cantsyn>
```

**同时生成两个模块代码**（用户说"生成 stbm 和 cantsyn 代码" / "把两个模块都生成了"）：

```
python <skill_path>/scripts/timesync_codegen.py --module both
```

`--module` 接受：
- 单个：`stbm` / `cantsyn`
- 关键字：**`both`（推荐）** —— 严格 = `stbm,cantsyn`，只生成 TimeSync 这两个子模块对应的代码，**不会**动 AEEE Pro 项目里其它 BSW 模块（Com / CanIf / EcuM 等）
- 关键字：`all` —— 同 `both` 的别名（保留兼容；因为 "all" 在 AEEE 语境下容易误读成"所有 BSW 模块"，**不推荐**，首选 `both`）
- 列表：`stbm,cantsyn`（显式、无歧义，与 `both` 等价）

脚本内部**串行**跑两个子进程，LLM 只需**一次 tool call**，不用自己拆两轮。
（硬约束 §"一次只发一个真实的工具调用" 对多模块 codegen **不再适用** —— 因为脚本已经把串行化做完了。）

脚本会自动**从 `<pver>/_metadata/mic/variants.mic` 解析**该 variant 启用的 PVER 内 ARXML 真路径作为 `--arxml`（见上面"`--arxml` 自动解析"——**SARA Input 永远不被改**），
把 `--modified` 补成 `$SARA_PROJECT_OUTPUT_DIR/cubas_timesync_workflow/<Module>_EcucValues.arxml`（旧版 `_new.arxml` 路径仍被自动发现兜底）；
`--project-path` / `--variant` 从 `.sara_timesync_config.json` 读。

修改版 ARXML 不存在（还没做过 apply）时，脚本返回 `success=true` +
`needs_apply: true` + `[ACTION REQUIRED]` 消息，LLM 应提示用户"先跑 apply"，
**不要**擅自跑 apply。

**首次配置**（用户给了 PVER 并从 list_variants 选好 variant 之后）：

```
python <skill_path>/scripts/timesync_codegen.py --module <stbm|cantsyn> \
    --project-path <用户提供的 CUBAS PVER 绝对路径> \
    --variant <用户从 list_variants 选的 variant 名，如 Zeekr_CC1E> \
    --save
```

**严禁**在任何时候把 active project 的 `model` 字段（`CC1E`）当成 `--variant` 填进去 —— 这是非法值，AEEE 会以 "Cannot set the variant …" 报错。

**严禁幻想参数**：脚本只支持 `--module` / `--arxml` / `--modified` / `--project-path` / `--variant` / `--save` / `--mode` / `--action` / `--recipes` / `--no-backup` / `--codegen-cmd`。**禁止**发明 `--auto` / `--detect` / `--list-*` 这种不存在的 flag，argparse 会直接报错。

#### 默认行为

1. 备份 **PVER 内**真实 ARXML 为 `<pver_arxml>.bak_YYYYMMDD-HHMMSS`（如需跳过加 `--no-backup`）。**SARA Input 不被备份也不被覆盖** —— 它是只读 baseline 快照（NOTES.md #31）；
2. 把修改版 ARXML 覆盖到 **PVER 内**真实 ARXML 路径（mic 解析得出，不是 SARA Input）；
3. 调用 skill 内嵌的 `bsw_codegen.cmd`，默认 `-cdgb rebuild`（可用 `--mode bsw` / `--action build` 切换）。

**目标位置政策**（每次 codegen 启动 log 顶部都会提示）：`SARA Input is read-only; backup + replace target the PVER ARXML above.`。如果 envelope `arxml` 字段指向 SARA Input 路径而不是 PVER 路径 → 是回归 bug，要立刻报。

#### 失败兜底

- 修改版 ARXML **不存在** → 提示用户"尚未做 apply，请先生成修改版 ARXML，再生成代码"，不要调 codegen。
- `--project-path` 下缺少 cubas 项目结构 → 按脚本 stderr 汇报。
- `bsw_codegen.cmd` 返回非 0 → 同时呈现返回 JSON 里的：
  - `log_tail`：脚本自身日志末尾 30 行
  - `cdgb_log_dirs.bsw_log`：AEEE Pro / CDGB 真实构建日志目录（`<pver>/_builds/<variant>/_log/bsw/`）
  - `cdgb_log_dirs.actions`：每个 action 的详细日志目录（`<pver>/_builds/<variant>/.buildframework/default/actionLogging/`）
  - 提醒 `.bak_<ts>` 保留在原位置可手动回滚。

#### AEEE Pro / bsw_codegen 硬性知识点(详见 reference/bsw_codegen_usage.md)

- **`-p` 是 AEEE workspace 层**（如 `...\config\cubas\AEEE_mic_J6e`），不是仓库根。`timesync_codegen.py` 会自动规范化；但用户显式给路径时也要遵守这个层级。
- **`-m` 是 `variants.mic` 里 `[conf:<name>]` 段的真实名字**（例：`Zeekr_CC1E`），不是车型简称（`CC1E`）。
- **`-r` 是性能关键参数**，必须带上模块对应的 action IDs。只跑 `-r` 指定动作约 30 秒；不带 `-r` 会走完整 rebuild 约 13 分钟（26x 慢），而且容易因为无关模块报错而失败。`timesync_codegen.py` 会按 ARXML 文件名自动选：
  - StbM → `StbM_Validate,StbM_Generate`（oAW 模板命名）
  - CanTSyn → `CanTSynValidator,CanTSynGenerator`（**Java 类命名，无下划线、带 or 结尾** — 因为 CanTSyn 的生成器是 Java 实现的，见 `cubas/CanStack/CanTSyn/src-java/cantsyn/`；用 `CanTSyn_Validate` / `CanTSyn_Generate` 会被 AEEE Pro 拒绝为 `No Action or Cluster with id ... found!`）
  - 任何情况下都可用 `--recipes` 显式覆盖。
- **如果遇到 `No Action or Cluster with id '<X>' found!`** → 真实 action 名与硬编码不符。手动查 `<PVER>/cubas/<Stack>/<Module>/src-java/<Module>_BAMF.arxml` 或 `.../src/<Module>_BAMF.arxml` 里的 `<SHORT-NAME>` 元素拿到真名，然后用 `--recipes <真名1>,<真名2>` 覆盖。
- **"仅验证"场景**（用户说"检查下 stbm 配置是否合法"/"只验证不生成"）→ 传 `--recipes StbM_Validate`（StbM）或 `--recipes CanTSynValidator`（CanTSyn），各自去掉 generator 部分。
- **不能同时开 GUI 和 headless**：如果用户 ISOLAR-B GUI 还开着跑 codegen 会报错。失败时提醒用户先关 GUI 再重试。
- **超时**：`run_skill_script` 默认 120s（`agent/subprocess_tool.py::DEFAULT_TIMEOUT`），单模块 codegen ~30s 没问题；调用方（LLM）想跑完整 rebuild（~13min）必须显式 `timeout=1200` 以上。
- **LLM 调用挂死防护（NOTES.md #32, 2026-05-14）**：extract 阶段调 LLM 时单 chunk 受 `LLM_REQUEST_TIMEOUT` 环境变量限制（默认 60s），重试由 `LLM_MAX_RETRIES` 控制（默认 1，原 2）。stderr 现在每个 chunk 都打 `Chunk i/N done after Xs` 或 `Chunk i/N FAILED after Xs: ExceptionType: msg`——挂死能在 60s 内被拉回并定位到具体 chunk + 异常类型；用户 / LLM 应**直接转述这一行**而不是自编"原因分析"。如果某个文档非常大确实需要更长，调高 `LLM_REQUEST_TIMEOUT=120` 之类。

#### 汇报

**【最高优先级硬规则 — codegen tool_result 处理（2026-05-12 v13 加强版）】**

收到 `timesync_codegen.py` 的 tool_result 时，**第一句话必须是 ✓ SUCCESS 或 ✗ FAILED 的成败结论**。判定依据**仅有一个**：tool_result envelope 顶级 `success` 字段（`true` / `false`），辅以脚本 stdout 末尾的 `===== FINAL STATUS =====` 块原文。

**事实约束（NOTES.md #30，2026-05-12 v13 复盘）**：tool_result 事件到达 LLM 时，subprocess **已经退出**（无论 success 还是 failure）。脚本不会"还在跑"——任何"进行中 / 等待最终结果"的措辞都是 LLM 凭空臆造的，违反工具调用的执行模型。

**判定流程（机械执行，不要 reasoning）**：

1. 看 tool_result `success` 字段：
   - `true` → 第一句话必须是 ✅ 类汇报（"✓ codegen 成功"或类似）
   - `false` → 第一句话必须是 ❌ 类汇报（"✗ codegen 失败"或类似）
2. 然后从 envelope 拿这些字段填模板（见后面"成功时汇报模板" / "失败时"）：
   - `summary_line`（一句话原文）
   - `codegen_output_dir` / `codegen_output_files` / `arxml` / `backup_path` / `codegen_exit_code`
   - `log_tail`（失败时）
3. 任何关于"接下来等待 / 几分钟 / 请稍候"的句子**绝对禁止出现**——结果已经在手里。

**反面例子（这些都是违规，2026-05-12 v12 LLM 真实犯过）**：

```
✗ ## 🛠️ 代码生成进行中...                       ← 违规：tool_result 已到达，没"进行中"
✗ ### ⚠ 等待最终结果                             ← 违规：结果已经在 envelope 里了
✗ 代码生成通常需要 30-60 秒完成。请等待工具返回最终状态：← 违规：工具已返回
✗ 当前阶段: Clean 阶段正在进行中...               ← 违规：这是 stdout 早期日志，结果是末尾的 FINAL STATUS
✗ 请稍候... (工具正在后台执行中)                  ← 违规：工具不在后台
```

**正面例子（满足规则）**：

```
✅ CanTSyn codegen 成功 — 4 files under C:\pj-...\_builds\Zeekr_CC1E\_out
   - CanTSyn_Cfg.c / .h
   - CanTSyn_PBcfg.c / .h
   ARXML 已替换并备份在 CanTSyn_EcucValues.arxml.bak_20260512-195659
   exit code: 0
```

```
✗ CanTSyn codegen 失败 — exit code 5
   日志末尾：
     [error] No Action or Cluster with id 'CanTSyn_Validate' found!
   提示：可能是 action 名错了，参考 reference/bsw_codegen_usage.md §"典型陷阱"
   备份已留在 .bak_20260512-195659（可手动回滚）
```

---

**决定成功/失败的唯一信号**：脚本 stdout 末尾有这样一段：

```
===== FINAL STATUS =====
✓ StbM codegen SUCCESS — N files under <路径> ...
========================
```

或

```
===== FINAL STATUS =====
✗ StbM codegen FAILED — exit code <N> ...
========================
```

看到 `✓ SUCCESS` → **立即**回复用户"代码生成成功"；看到 `✗ FAILED` → 按失败兜底处理。

**严禁行为**：
- ❌ 根据 stdout 里 `XX_Validate :: Success` / `XX_Prepare :: Success` 这种**模块内部进度日志**判断整体成功 — 这些是**中间状态**，不代表工具结束。
- ❌ 写"代码生成已启动 / 正在执行 / 构建流程进行中 / 请稍候…" — tool_result 事件到达时工具**已经结束**，不要描述进行时。
- ❌ 基于 LLM 自己对日志的解读，绕过 `FINAL STATUS` 下结论。
- ❌ **严禁渲染"进度卡片"**——含"📊 执行状态 / 当前阶段 / ⚠ 等待最终结果 / 请稍候 / 请等待 / 工具正在后台执行" 任一关键词的 markdown 卡片**都是违规**，必须用上面的"正面例子"模板代替。
- ❌ 把 envelope 的 stdout 中段（"Clean 阶段..." / "Phase X..."）当作"当前状态"播报——那是历史日志，**结果在 envelope 顶级 success 字段 + stdout 末尾 FINAL STATUS**。

成功时汇报模板（简短，3-5 行内搞定）：

- 一句话确认：**`summary_line` 原文**（例："✓ StbM codegen SUCCESS — 6 files under ..."）
- **代码生成位置**：`codegen_output_dir` 字段原值
- **产出文件**：`codegen_output_files` 列表，列前 5~10 个 `.c` / `.h` 文件名
- **被替换的 PVER ARXML** + **备份路径**：`arxml` 字段（**PVER 内**真实路径）和 `backup_path` 字段（同位置 `.bak_<ts>`）。可选附 `arxml_source`（`pver_mic` = 自动解析 / `arg` = 显式 `--arxml`）让用户知道 target 来源。**注意**：`arxml` 不应该指向 SARA Input —— 如果是说明 mic 解析失败回退了，要警告用户。
- 退出码：`codegen_exit_code`（= 0）

失败时（`success=false` 或 `codegen_exit_code` 非 0）：

- 呈现 `log_tail` 末尾 30 行（脚本已自动截取）。
- 告知 `backup_path`，提醒 `.bak_<ts>` 文件保留在原位置，可用于手动回滚。
- **不要**重试 / 不要自作主张改参数再跑一次，等用户下指令。

## 硬约束

- `--module` 的值必须与 params 文件匹配：StbM 的 xlsx 不能用到 CanTSyn 的 ARXML。
- "提取参数" 默认 **只出 Excel**，不自动 apply；用户明确要求 "一键 / 提取并应用" 才加 `--apply-arxml`。
- codegen 会覆盖**PVER 内**真实 ARXML（不是 SARA Input —— 它永远只读，NOTES.md #31），必须在用户明确同意后再执行；默认做 `.bak` 备份，非必要不要加 `--no-backup`。
- 展示文件路径时使用工具实际返回的路径，不得缩写或虚构。
- **一次只发一个真实的工具调用**。即使用户在同一句话里让你"同时 / 一起 / 依次"处理 StbM 和 CanTSyn，也必须拆成两轮：
  1. 发一次 StbM 的 `timesync_apply`（或 `timesync_extract`）工具调用 → 等真实的 tool_result 事件回来；
  2. 基于 tool_result 再发一次 CanTSyn 的工具调用。
  
  严禁在同一条 assistant 消息里既描述"第一步/第二步"又把第二步的调用以 ``<tool_call>`` / ``<function>`` / 伪 XML / 纯文本形式写出来 —— 这些文本不会被框架解析成真实调用，结果是只有第一步跑了、第二步被用户看作"卡住"。
- 需要串联两个模块时的推荐话术："先处理 StbM，等我收到结果后再处理 CanTSyn。"让用户心里清楚下一轮还要再等一次。

## 环境依赖（Cursor / Claude 场景）

skill 内置最简 LLM 客户端 `scripts/_llm_client.py`，运行 `timesync_extract.py` 前请先设置：

```
LLM_API_KEY=sk-...
LLM_BASE_URL=https://api.openai.com/v1
LLM_MODEL=gpt-4o-mini
# 可选
LLM_TEMP=0.3
LLM_SSL_VERIFY=true
LLM_USE_SYSTEM_PROXY=true
```

SARA 工程下无需额外配置（会自动走 `config/llm_config.yaml` + `.env.local`）。