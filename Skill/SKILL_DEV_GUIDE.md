# Octopus Skill 开发指南

> 本指南面向所有想在 Octopus 里新增 Skill 的开发者。
> 读完后你应该能：独立创建一个合规的 Skill、理解 SkillsManager 的自动扫描与注入机制、并掌握"主文档短小 + 子文档详尽"的分层设计原则。
>
> ⚠️ 如果你只想快速创建一个 Skill，可以直接调用内置技能 **SkillCreator**（说"新建一个技能"即可），它会按本指南的规范帮你生成。

---

## 1. Skill 是什么

Skill 是一种**按需调用的领域知识包**。每个 Skill 用一份 `SKILL.md` 说明文件描述"这个技能干什么、要调用哪些工具/脚本、按什么流程走、有哪些约束"。

### 1.1 现行机制：自动扫描 + 无条件注入 + LLM 自主判断

Octopus **已经不再使用关键词触发**。当前机制（见 [Skill/SkillsManager/SkillScan.py](SkillsManager/SkillScan.py)）分三步：

1. **启动时全量扫描**：Agent 进程启动调用 `InitSkillManager()`，遍历 `Skill/` 下每个子目录，读取其中的 `SKILL.md`，解析文件开头的 YAML Frontmatter（`name` + `description`），把所有合法技能汇总成一张清单，写入缓存 [skills_List_cache.json](SkillsManager/skills_List_cache.json) 并加载到内存。
2. **无条件注入系统提示词**：每次新建会话或切换角色时，`_build_system_prompt_with_skills()`（见 [SessionManage/SessionControl.py](../SessionManage/SessionControl.py)）会调用 `GetSkillsPromptText()`，把**全部技能**以 `<skills>` 清单形式追加到系统提示词末尾，格式形如：
   ```
   <skills>
   当前系统挂载以下技能，你可在需要时调用对应能力（无需关键词触发，按需自主判断）：
   1. MarkItDown - 将PDF、Word...转换为Markdown文本...（路径: Skill/MarkItDown/SKILL.md）
   2. CodeCommit - 提交代码到Git...（路径: Skill/CodeCommit/SKILL.md）
   ...
   </skills>
   ```
3. **LLM 自主判断调用**：模型看到这张清单后，**根据用户意图和每个技能的 `description` 语义**自行判断是否需要某项能力；需要时主动 `Read` 对应 `path` 指向的 `SKILL.md` 全文，按里面的指引调用工具/脚本。

> 💡 关键转变：技能是否被"激活"完全取决于 `description` 写得够不够清晰——它要能告诉模型"什么场景下该用我"。**清单里只注入 name+description+path 这三项**，`SKILL.md` 正文不会进清单，只有模型主动读取时才注入。这既省 token，又把"何时用"的决策权交给模型。

### 2.2 旧机制已废弃（重要）

历史上 Octopus 用过 `Skill/Router/skill_router.yaml` + `SkillTrigger.py` 的"关键词子串匹配触发"方案。**该方案已整体删除**：

- `Skill/Router/` 目录已不存在，`skill_router.yaml` 与 `SkillTrigger.py` 均已移除。
- 全代码库已无 `skill_router` / `SkillTrigger` / `triggers.keywords` 的引用。
- 因此：**新建 Skill 无需、也无法"注册到路由表"**——只要 `SKILL.md` 合规就会被自动扫描。

> ⚠️ 连带过时点：`Skill/SkillGenerator/` 这个旧技能生成器仍在往不存在的 `Skill/Router/skill_router.yaml` 追加注册（见其 `generator.py` 的 `_register_to_router`），在新机制下这一步无效。**新建 Skill 请用 SkillCreator，不要用 SkillGenerator。** 该工具待清理。

---

## 2. 目录结构规范

### 2.1 所有 Skill 都开发在 `Skill/` 下

```
Octopus/Skill/
├── SkillsManager/              # 技能管理器（基础设施，不要往这里放业务 Skill）
│   ├── SkillScan.py            # 扫描、缓存、注入逻辑
│   └── skills_List_cache.json  # 自动生成的技能清单缓存（勿手改）
├── MarkItDown/                 # 已有 Skill：文档转 Markdown
│   ├── SKILL.md                # ★ 入口说明（扫描器认的就是这个）
│   └── markitdown_convert.py   # 业务脚本
├── CodeCommit/                 # 已有 Skill：Git 提交
│   ├── SKILL.md
│   └── versioning.md           # 子文档
├── AurixHexAnalyzer/           # 已有 Skill：AURIX UCB 分析
│   ├── SKILL.md
│   ├── aurix_hex_analyzer.py
│   └── ucb_layout_details.md   # 子文档
├── SkillCreator/               # 元技能：帮你创建新 Skill
│   └── SKILL.md
└── SKILL_DEV_GUIDE.md          # 本文件
```

> 真实技能池以 [skills_List_cache.json](SkillsManager/skills_List_cache.json) 为准（启动时自动刷新）。

### 2.2 一个 Skill = 一个独立文件夹

- **命名要合理**：用能体现领域含义的名字，PascalCase 或 kebab-case 均可（现有技能两种都有，如 `CodeCommit`、`animation-vocabulary`）。不要用 `skill1`、`test`、`new` 这类无意义名字。
- **文件夹内必须有一个说明 md 文件**，统一命名为 `SKILL.md`。这是 Skill 的入口，也是 SkillsManager 唯一会扫描的文件。
- **其他脚本按需放**：`.py` 脚本、子说明文档、示例数据、参考资料等都放在同一文件夹内，保持自包含。

最小合法结构：

```
Skill/YourSkill/
├── SKILL.md        # 必须，入口说明（带 YAML 头）
└── (其他脚本/子文档，按需)
```

> 🔴 现状反面教材：`EBArxmlSplit/` 目前只有 `ArxmlSpilt.py`，**缺 `SKILL.md`**。SkillsManager 扫描时会跳过它（日志记 "无 SKILL.md"），因此它**不会出现在技能清单里，模型永远不会知道有这个能力**。新建 Skill 时务必保证文件夹内有合规的 `SKILL.md`。

### 2.3 哪些目录会被扫描、哪些会被排除

SkillsManager 只扫描 `Skill/` 下的**一级子目录**，且排除基础设施目录：

- **排除**：`SkillsManager`（管理器自身）、`__pycache__`。
- **跳过**：没有 `SKILL.md` 的子目录（如上文的 `EBArxmlSplit`）。
- **不递归**：`SKILL.md` 必须放在 `Skill/<技能名>/SKILL.md` 这一层，放更深层的子目录里不会被扫到。

---

## 3. SKILL.md 怎么写（核心）

### 3.1 第一原则：短

`SKILL.md` 全文会在模型"决定调用该技能"后被**完整 Read 进上下文**。所以它必须短小精悍，建议：

- 控制在 **150 行以内 / 6KB 以内**。
- 只写"全局视图"：这个 Skill 干什么、要调用哪些工具/脚本、每个工具一句话描述、整体流程、关键约束。
- **不要**在主文档里堆砌大量参数说明、长篇示例、完整 API 文档——那些放到子文档里，让模型按需去读。

> 注：清单注入阶段只取 YAML 头的 name+description，正文不进清单；但模型一旦决定用这个技能就会 Read 全文。所以"短"依然重要——它直接决定每次调用该技能时的 token 开销。

### 3.2 YAML Frontmatter（必须）

文件开头必须有标准的 YAML 头，**这是扫描器识别技能的唯一依据**：

```markdown
---
name: <SkillName>
description: <一句话说明这个 Skill 干什么、什么场景下该用。>
---
```

- `name`：技能名，与文件夹名保持一致最省心。**不能为空**。
- `description`：**全文最重要的字段**。它会被注入技能清单，模型完全靠它的语义判断"何时该用我"。所以务必写清楚：解决什么问题 + 适用场景。**不能为空**。
  - 反例：`description: 一个有用的工具` —— 模型无从判断何时调用。
  - 正例：`description: 将PDF、Word、Excel、PPT、HTML等文档转换为Markdown文本，基于微软MarkItDown工具。` —— 场景清晰。
- 若 YAML 头缺失或 `name`/`description` 为空，扫描器会回退用文件夹名当 name、正文第一行当 description，并打 warning——但回退的 description 通常质量很差，**不要依赖回退**。

> ⚠️ 关于"触发词"：部分老技能的 description 里还写着 `触发词：xxx、xxx`（如 CodeCommit、RoleCreator）。**这只是历史遗留文案，现在没有任何匹配作用**——既不存在关键词触发逻辑，`description` 也只作为整段语义被模型理解。新写技能时不必再堆"触发词"，把场景和用途讲清楚即可。

### 3.3 主文档该写什么

一份好的 `SKILL.md` 通常包含以下小节（按需取舍）：

1. **一句话定位**：本 Skill 解决什么问题。
2. **可用工具/脚本清单**：列出要用的工具名 + 一句话描述。这是模型决定"调用谁"的依据。
3. **整体流程**：分步骤说明先做什么、后做什么。
4. **关键约束/注意事项**：容易踩坑的点（编码、路径、权限、危险操作需确认等）。
5. **子文档索引**：指向更详尽的子说明文件（见第 4 节）。

### 3.4 主文档模板

```markdown
---
name: <SkillName>
description: <一句话说明这个 Skill 干什么、什么场景下该用。>
---

# <SkillName> 技能

<一句话定位：本 Skill 解决什么问题。>

## 可用工具
- `xxx.py` -- 一句话描述这个脚本干什么。
- `yyy`（Octopus 内置工具）-- 一句话描述。

## 使用流程
1. 确认输入与输出。
2. 运行 xxx.py（通过 python_exec 等工具执行）。
3. 汇报结果。

## 注意事项
- 输出目录不存在会自动创建。
- 危险操作执行前先用 ask_user_question 跟用户确认。

## 详细参考
- 拆分算法与参数说明见 [split_detail.md](split_detail.md)
- 常见报错排查见 [troubleshooting.md](troubleshooting.md)
```

可参考现有技能的实际写法：[MarkItDown/SKILL.md](MarkItDown/SKILL.md)、[CodeCommit/SKILL.md](CodeCommit/SKILL.md)、[AurixHexAnalyzer/SKILL.md](AurixHexAnalyzer/SKILL.md)。

---

## 4. 子文档：详尽内容下沉

当某个工具的用法、参数、示例较多时，**不要写进 `SKILL.md`**，而是拆成子文档，在主文档里索引。

### 4.1 为什么要分层

- 主文档（主动 Read 时注入）：回答"用哪个工具、什么场景用"——省 token。
- 子文档（按需 Read）：回答"具体怎么用、参数怎么填、举个完整例子"——模型需要时才读。

### 4.2 子文档怎么放

放在同一个 Skill 文件夹内，命名语义化：

```
Skill/YourSkill/
├── SKILL.md            # 主文档（短）
├── split_detail.md     # 子文档：算法详解
├── troubleshooting.md  # 子文档：报错排查
└── xxx.py
```

### 4.3 在主文档里索引子文档

用 markdown 链接写**相对路径**（相对项目根目录，与扫描器生成的 `path` 风格一致），模型识别到路径后会按需 `Read`：

```markdown
## 详细参考
- 拆分算法与完整参数见 [split_detail.md](Skill/YourSkill/split_detail.md)
- 完整示例与报错排查见 [examples.md](Skill/YourSkill/examples.md)
```

> 也可写相对当前文件的短路径（如 `[split_detail.md](split_detail.md)`），两种写法现有技能都在用。

### 4.4 子文档写法

子文档可以放开写：完整参数表、多步骤示例、边界情况、错误码说明等。例如 `split_detail.md`：

```markdown
# xxx.py 详细用法

## 函数签名
split_arxml(input_file, output_dir)
- input_file: 待拆分的 .arxml 绝对路径
- output_dir: 输出目录，不存在则自动创建

## 示例
（这里可以放完整的调用示例、输入输出对照、边界情况说明……）
```

> 💡 子文档**不会被自动注入**，只有当模型判断需要详细信息时才会主动读取。所以主文档里的索引描述要足够清晰，让模型知道"想要 X 信息就去读 Y 文件"。

---

## 5. 不需要注册：自动生效

**新建 Skill 后无需任何注册步骤。** 只要满足：

1. 文件夹在 `Skill/` 下一级子目录（非排除目录）；
2. 文件夹内有合规的 `SKILL.md`（带非空的 `name` + `description`）；

下一次启动 Octopus 时，SkillsManager 就会自动扫描到它、写进缓存、注入到新会话的系统提示词清单里，模型即可按需调用。

### 5.1 扫描时机与缓存

- **启动时扫描一次**：`InitSkillManager()` 在 Agent 进程启动时调用，做时间戳对表——若缓存不存在、技能数量变化、或任一 `SKILL.md` 比缓存新，就全量重扫并刷新 [skills_List_cache.json](SkillsManager/skills_List_cache.json)。
- **运行期不热重载**：Watchdog 已移除，**会话进行中新建/修改的技能不会即时生效**，需重启 Octopus（或重开 Agent 进程）。
- **缓存文件勿手改**：`skills_List_cache.json` 是自动产物，手动改了也会在下次扫描时被覆盖。要增删技能，直接操作 `Skill/` 下的文件夹与 `SKILL.md`。

### 5.2 验证技能是否被识别

两种方式自检：

1. 看 [skills_List_cache.json](SkillsManager/skills_List_cache.json) 的 `skills` 数组里有没有你的技能（重启后刷新）。
2. 直接运行扫描器自测：
   ```bash
   python Skill/SkillsManager/SkillScan.py
   ```
   会打印当前扫描到的全部技能的 name / description / path。

---

## 6. 完整示例：从零建一个新 Skill

以"CAN 报文解码"为例。

**第 1 步**：建文件夹与文件

```
Skill/CanDecoder/
├── SKILL.md          # 主文档（短）
├── decode_detail.md  # 子文档（详尽示例）
└── can_decode.py     # 业务脚本
```

**第 2 步**：写主文档 `SKILL.md`（包含 YAML 头，保持短小）

```markdown
---
name: CanDecoder
description: 把 CAN 报文（hex）按 DBC 定义解码成物理值。当用户提供 CAN 报文 hex 与 DBC 文件、需要还原信号物理含义时使用。
---

# CanDecoder 技能

把 CAN 报文（hex）按 DBC 定义解码成物理值。

## 可用工具
- `can_decode.py` -- 输入报文 hex 与 DBC 路径，输出信号物理值表。

## 使用流程
1. 确认 DBC 文件路径与待解码报文。
2. 运行 can_decode.py。
3. 汇报解码结果。

## 详细参考
- 参数说明与完整示例见 [decode_detail.md](Skill/CanDecoder/decode_detail.md)
```

**第 3 步**：把详尽内容写进 `decode_detail.md`（参数表、多组示例、边界情况）。

**第 4 步**：重启 Octopus（或重开 Agent 进程），让 SkillsManager 扫描到新技能。

**第 5 步**：自检（见第 7 节清单）——确认技能已出现在 `skills_List_cache.json` 中。

> 注：上面没有"注册到 yaml"这一步了——这是和旧指南最大的区别。

---

## 7. 上线前自检清单

- [ ] 文件夹放在 `Skill/` 下一级子目录，命名语义化。
- [ ] 文件夹内有 `SKILL.md` 入口文件，**且文件开头有标准 YAML Frontmatter（`name` + `description` 均非空）**。
- [ ] `description` 写清了"解决什么问题 + 什么场景用"，而不是空泛的一句话（这是模型判断是否调用的唯一依据）。
- [ ] `SKILL.md` 控制在 150 行 / 6KB 以内，只写全局视图。
- [ ] 详尽内容已下沉到子文档，并在主文档用相对路径索引。
- [ ] **无需注册路由**——确认 `Skill/Router/` 已不存在，不要再去创建 `skill_router.yaml`。
- [ ] 重启 Octopus 后，技能已出现在 [skills_List_cache.json](SkillsManager/skills_List_cache.json)（或运行 `python Skill/SkillsManager/SkillScan.py` 可见）。
- [ ] 关键词不再需要——不要再花时间设计"触发词"，把精力放在 `description` 的语义清晰度上。
- [ ] 脚本（若有）函数有注释，关键逻辑有注释（遵循项目代码规范）。

---

## 8. 常见错误

| 现象 | 原因 | 解决 |
|------|------|------|
| 技能没出现在清单里、模型不会用 | 缺 `SKILL.md`，或 YAML 头 `name`/`description` 为空 | 补建合规 `SKILL.md`，确保 `name`+`description` 非空 |
| 技能没出现在清单里 | 文件夹放在了二级或更深子目录，或落在 `SkillsManager`/`__pycache__` | `SKILL.md` 必须在 `Skill/<技能名>/SKILL.md` 这一层 |
| 改了 `SKILL.md` 但清单没更新 | 运行期不热重载 | 重启 Octopus（或重开 Agent 进程）触发重新扫描 |
| 模型知道有这技能却不调用 | `description` 太空泛，模型判断不了适用场景 | 重写 `description`，写明"解决什么 + 何时用" |
| 每次调用该技能 token 暴涨 | `SKILL.md` 写太大 | 拆子文档，主文档只留全局视图 |
| 模型不知道工具细节 | 主文档没索引子文档 | 在主文档加"详细参考"链接 |
| 误以为要"注册到 skill_router.yaml" | 看了过时资料 | 旧路由机制已删除，无需注册，合规 `SKILL.md` 自动生效 |
| 手改了 `skills_List_cache.json` 不生效 | 它是自动产物，下次扫描会被覆盖 | 改 `SKILL.md` 本身，不要改缓存文件 |