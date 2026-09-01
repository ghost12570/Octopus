# 2026 年面向 LLM/Agent 的网络检索工具最先进做法 - 综合研究报告

> **用途**：Octopus web 工具集重构的依据。基于 2026-07-26 一次深度调研的 94 个 agent 素材综合而成（1 Scope + 6 Web Searcher + 27 Source Extractor + 61 Adversarial Verifier，其中 5 张 refuted 票、56 张 confirmed）。
> **采集时点**：2026-07-25 ~ 2026-07-26。下文价格/版本均指"截至素材采集时"。
> **素材局限**：LangChain/LlamaIndex、Claude Code/Cursor 内置 web 工具、Serper 一手来源不足；Octopus 完整 9 工具清单基于 searcher snippet 推断，需从代码库确认。

---

## 维度 1：架构分层与工具粒度

**核心结论：业界共识是「能力动词分立 + 连接路径分层 + 对 Agent 暴露面最小化」三件事并行，而非「单一 mega-tool」或「平铺多工具」。**

### 1.1 能力动词分立

| 厂商 | 能力动词 |
|---|---|
| **Tavily** | Search / Extract / Map / Crawl / Research（5个） |
| **Exa** | search / contents / answer / findSimilar / monitors / agent/runs（4-6个） |
| **Firecrawl** | scrape / crawl / map / extract / search / interact(browser) / agent |
| **Jina** | read_url / search_web / ...（19 个 MCP 工具） |
| **Brave** | web / local / video / image / news / summarizer / ...（8 个 MCP 工具） |

**没有任何一家主流厂商采用「单一 mega-tool」**。

### 1.2 Tavily 的三层连接路径分层（Octopus 重构的直接参照）

- **SDK/API 层**：生产应用运行时（app 直接调 REST/SDK）
- **MCP 层**：团队/组织共享、治理化访问（Cursor、Claude Code 等多 agent 共享）
- **CLI + Skills 层**：单开发者本地会话（快速试错）

Firecrawl 完全镜像这套分层。

### 1.3 对 Agent 暴露面最小化--反驳 Octopus 9 工具的最强证据

**整个调研里最重要的一条**：尽管后端能力动词有 5-8 个，**对 Agent 实际暴露的默认工具数普遍只有 2-3 个**，重型能力 opt-in：

- **Exa MCP**：默认只暴露 `web_search_exa` + `web_fetch_exa` **两个**；`agent_run`（多步研究）和 `web_search_advanced_exa` 需 `?tools=` 显式 opt-in。Exa 自述哲学："默认 Agent 面保持最小化（2个面向简单快速查询的工具），把高级过滤和多步研究留作显式 opt-in"
- **Tavily MCP**：默认只暴露 `tavily-search` + `tavily-extract` **两个**（非全部 5 个能力），通过 `DEFAULT_PARAMETERS` header/env 注入 `search_depth`、`max_results` 默认值，Agent 不必每次传参
- **Jina MCP**：注册 19 个工具，但用 `?include_tools=`/`?exclude_tools=` 服务端过滤--**理由明确写着"每个注册的 MCP 工具都消耗 context-window tokens（name+description+schema）"**

**对 Octopus 的直接启示**：当前 9 个 web 工具平铺给 Agent 是反模式。业界标杆是「**2-3 个默认工具 + opt-in 重型能力 + 适配层注入默认参数**」。

### 1.4 单一动词 + depth 旋钮的反例（Exa）

Exa 把"搜索深度"折叠进**一个** /search 端点的 `type` 枚举--`instant / fast / auto(默认) / deep-lite / deep / deep-reasoning`。这意味着 Octopus 当前 `web_search` 与 `web_search_deep` 的"深度差异"，业界是用**一个动词 + depth 参数**表达的，而非两个工具。

---

## 维度 2：搜索-抓取-抽取的分离边界

**核心结论：业界一致把 Search（未知 URL 的发现）与 Extract/Fetch（已知 URL -> markdown）拆成独立能力。但"合一调用"作为语法糖并存--二者不互斥。**

### 2.1 Search vs Extract 是 first-class 分离的

- **Tavily**：`search()` 接 query；`extract()` 接最多 20 个 URL 返回 raw_content。官方推荐 **Search->Extract 两步流程**。keyless 模式只支持 search 和 extract--**search+extract 是基线层**
- **Exa**：独立 `POST /contents` 端点（URL->内容/摘要/metadata，$1/1k 页），与 `/search` 分离定价。⚠️ extractor 曾声称"Exa 未拆分"，**此声明被 3 票 high-confidence refuted**。真相：Exa 同时提供合一调用（/search 内联 contents）和分离调用（独立 /contents）
- **Jina**：物理上分两个主机名--`r.jina.ai`（读 URL）与 `s.jina.ai`（搜索 SERP）
- **Firecrawl**：明确分离 search（发现）与 scrape（已知 URL -> 干净 markdown，自动处理 JS 渲染和反爬）
- **MCP 官方参考实现**：有一个**单工具的 Fetch server**--接 URL 转 markdown，支持分块读--**fetch/extract 作为独立 URL->markdown API 的教科书示例**

### 2.2 "合一调用"作为语法糖并存

- **Exa** /search 的 `contents` 参数：一次调用同时返回搜索结果 + 内联内容
- **Tavily** search 的 `include_raw_content` 和 `include_answer`：单次 search 同时拿排名结果 + 合成答案 + 内联 markdown。但 Tavily **仍保留独立 Extract 端点**
- **Jina s.jina.ai**：自动对 top 5 搜索结果各跑一次 r.jina.ai 抽取，把 search->fetch->extract 压成一次调用

**结论**：分离是架构原则（独立能力/定价/SLA），合一是调用便利。Octopus 的 `web_search_deep`（search+extract+rerank+LLM synthesize 揉进一个工具）属于"**合一过度**"--把应该作为后端编排的深度研究流程，错误地暴露成了 Agent 工具。

### 2.3 URL->markdown 是 2026 年事实标准

`r.jina.ai` / Tavily Extract / Firecrawl scrape / Crawl4AI / MCP Fetch server 全部实现同一范式：**已知 URL -> 干净 markdown（带 token 控制、选择器、等待条件）**。这是 web 工具集中必须有且只需一个的层。

---

## 维度 3：MCP 化趋势

**核心结论：2026 年 web 检索工具的 MCP 化已是既成事实--所有主流厂商都提供 hosted remote MCP server（OAuth），MCP 成为对 Agent 暴露 web 能力的首选面，直接函数调用退居为 app 运行时（SDK）的次要路径。**

### 3.1 全员 MCP 化

| 厂商 | MCP 端点 | 认证 |
|---|---|---|
| Tavily | `https://mcp.tavily.com/mcp/` | API-key-in-URL 或 OAuth |
| Exa | `https://mcp.exa.ai/mcp` | OAuth，`?tools=` 选工具 |
| Firecrawl | `https://mcp.firecrawl.dev/v2/mcp`（含 keyless 免费档）+ 只读 `/v2/mcp-search`（6个只读工具，独立 OAuth） | OAuth / keyless |
| Jina | `https://mcp.jina.ai/v1`（Streamable HTTP，可部署 Cloudflare Workers） | freemium（read 无 key） |
| Brave | `@brave/brave-search-mcp-server`，STDIO + HTTP | API key |
| Crawl4AI | Docker 镜像内置 MCP，直连 Claude Code | 自托管 |

### 3.2 MCP 参考生态的演进信号

MCP 官方 reference-servers 仓库现在只保留 7 个 active reference server，**已 archive 掉原来的 Brave Search、Puppeteer、Google Drive/Maps、GitHub、Slack 等 web/data 工具**--Brave Search 标注"replaced by the official server"。web 工具已从中央参考仓库迁出，由各厂商自维护。**这是 MCP 化成熟的明确信号。**

### 3.3 关键工程实践（直接可用于 Octopus）

1. **DEFAULT_PARAMETERS 注入**：Tavily MCP 用 header/env 全局注入 `search_depth`、`max_results`，Agent 不必每次传参--适配层职责
2. **服务端工具过滤**：Jina 用 `?include_tools=`/`?exclude_tools=` 控制可见工具集，因为每个工具 schema 吃 context tokens
3. **25k token 响应硬上限**：Claude Code/Desktop/Cursor 对 MCP 工具响应固定 25k token 上限，Jina 据此对 read_url 做服务端按比例截断--**任何 extract 工具必须内置分块/截断**
4. **最小权限只读面**：Firecrawl 单开 `/v2/mcp-search` 只读端点（6 个只读工具，无页面内容抓取，独立 OAuth）--**最小权限 agent 面模式**

---

## 维度 4：抓取与反爬

**核心结论：成熟做法是「静态优先 + 引擎自动升级 + headless 作为独立 escape-hatch 层」三级阶梯，headless 浏览器是最后一道防线而非默认抽取器。**

### 4.1 三级抽取阶梯

| 层级 | 工具 | 适用 | 局限 |
|---|---|---|---|
| L1 静态 HTML 抽取 | **trafilatura**（6.3k星，Apache-2.0） | 已下载 HTML 的正文/metadata 抽取 | **不执行 JS**，对 SPA 盲 |
| L2 引擎自动选择 | **Jina Reader** `x-engine`：headless Chrome / curl-impersonate / auto | 单一入口覆盖静态+动态 | auto 需服务端智能判断 |
| L3 headless 浏览器 | **Crawl4AI**（~75k星，Playwright 内核，v0.9.2 发布 2026-07-15）/ Firecrawl interact / Playwright 直用 | JS 盾、Shadow DOM、cookie consent、SPA | 重、慢、运维风险 |

### 4.2 headless 浏览器的正确定位--独立 escape-hatch，不是默认抽取器

**对 Octopus `browser_action` 定位最关键的一条**：Firecrawl 把动态/JS 页面隔离到**独立的 `Interact` 能力**（Playwright session：click/navigate），**而不是把浏览器逻辑烤进 scrape 路径**。Firecrawl 工具链顺序：Search 找 URL -> Scrape 取干净内容 -> **Interact 处理后续页面动作**。

> 实测印证：Roger Ebert 的 Cloudflare managed challenge 连 headless 浏览器都过不了。headless 是 escape-hatch，不是万能反爬。

### 4.3 反爬检测--Crawl4AI v0.8.5 的三级检测 + 自动升级

- **Tier 1**：匹配已知厂商模式（Cloudflare / Akamai / DataDome / PerimeterX）
- **Tier 2**：捕获小页面上的通用封禁信号
- **Tier 3**：结构完整性检查（空壳 / 脚本重但无内容的页面）
- 检测到后**自动经 proxy 链重试**，再 fallback。作者指出"**假阳性代价低（fallback 兜底），假阴性意味着垃圾结果**"--宁可误判升级也不要漏判返回垃圾

### 4.4 其他抽取工程细节

- **Shadow DOM**：Crawl4AI v0.8.5 通过 patch `attachShadow` 强开 closed shadow root + 解析 `<slot>` 投影
- **Cookie consent**：Crawl4AI v0.8.5 一个 config flag 自动关闭 40+ CMP 平台（OneTrust/Cookiebot/Didomi/Quantcast）的 cookie 横幅
- **Jina Reader 自托管**：Apache-2.0，预构建 Docker 镜像 `ghcr.io/jina-ai/reader:oss` 内置 headless Chrome + LibreOffice + CJK 字体，stateless 运行。**这是 Octopus 免费/自托管 fetch+extract 引擎的强力候选**

**对 Octopus 的含义**：现有 `web_search_deep` 里的 trafilatura 步骤是对的（L1 静态层），但缺 L2 引擎选择和 L3 headless escape-hatch 的明确分层。`browser_action` 应定位为 L3 escape-hatch，而非与 trafilatura 平级。

---

## 维度 5：深度研究范式

**核心结论：深度研究的 canonical 范式是 STORM 范式--多视角提问 -> 模拟对话检索 -> outline 整理 -> 带引用合成。它应作为后端编排引擎存在，对 Agent 暴露为单个 opt-in 工具，而非拆成多个 Agent 工具。**

### 5.1 STORM--学术范式源头

STORM（Stanford OVAL，arXiv 2402.14207）定义了 canonical pipeline：
1. **发现多元视角**
2. **模拟多视角对话**："writers" 基于可信网络源向 topic expert 提问（**不是直接让 LLM 单次提问**--论文明确指出直接 prompt LLM 提问效果差）
3. **整理 outline**
4. **带引用合成全文**

实证：对比 outline-driven RAG baseline，STORM 文章"更有组织"（+25% 绝对）、覆盖更广（+10% 绝对）。失败模式：源偏见转移、无关事实过度关联--**检索质量和合成保真才是难题，不是工具管道**。

STORM 实现把**所有搜索后端抽象到单一 retrieval-module 接口**，暴露 10 个可插拔 retriever--**「单一入口、多后端」分层模式**，正是 Octopus 多 search 后端该走的路。

### 5.2 GPT-Researcher--开源落地标杆

- **planner/execution-agent 分离架构**：planner 生成研究问题，execution agents 收集信息，publisher 聚合成报告--**plan-then-execute 工具分层，而非把多个并行 search 工具暴露给 Agent**
- **retriever 层为可插拔抽象**：通过单一 env 配置组合（`RETRIEVER=tavily,mcp`）--MCP 作为 retriever 后端
- **默认 Tavily 为 web search 后端**--**Tavily 是开源研究 agent 事实标准的 LLM-friendly 搜索 API**
- **Deep Research 模式**：递归树状探索，约 5 分钟、$0.4/run--2026 深度研究的成本/延迟基准

### 5.3 商业 answer-engine-as-API 范式

- **Perplexity Sonar**：把检索/rerank/带引用合成烤进单一模型端点，深度研究作为更高 effort 档
- **Tavily Answer / Research**：search 的 `include_answer` 内联答案；独立 Research 端点做多步带引用合成（动态 4-250 credit/请求）
- **Exa Answer / Deep Search / Agent**：/answer 端点；Deep Search（$12-15/1k，多步 agent 研究带引用）；agent_run MCP 工具（effort: minimal/low/medium/high/xhigh/auto）

### 5.4 边界划分

```
[search 原语] -> [extract 原语] -> [rerank] -> [outline/multi-perspective] -> [synthesize w/ citations]
   分离层        分离层           可内联        编排层(不暴露给Agent)          合成层
```

**对 Octopus 的直接含义**：`web_search_deep`（7-backend + extract + rerank + LLM synthesize 揉成一个工具）违反了这个边界--它把编排层的能力暴露成了 Agent 工具。正确做法是 search/extract 作为分离原语，深度研究作为**上层编排**，对 Agent 暴露为**至多一个 opt-in research 工具**，甚至完全不暴露（由上层 harness 调度）。

---

## 维度 6：付费 API 横评

> 价格截至素材采集时（2026 年 7 月），厂商官方定价页 live fetch 确认。

| 厂商 | 定位 | 关键价格档 | 自带 extract/answer | MCP |
|---|---|---|---|---|
| **Tavily** | LLM-native 搜索全栈 | Free=1k credit/月；PAYG=$0.008/credit；Project=$30/月(4k)。Basic Search=1cr、Advanced=2cr；Extract=1cr/5URL；Research=动态4-250cr | ✅ Extract+Answer+Research | ✅ remote+OAuth |
| **Exa** | 神经/语义搜索 + contents-as-LLM-context（Cursor 是客户） | 注册送$20+$10/月；Search $7/1k；Contents $1/1k页；Deep Search $12-15/1k；Answer $5/1k；Agent $0.012-$1/run | ✅ Contents+Answer+Deep Search+Agent | ✅ remote+OAuth |
| **Jina** | URL->markdown 抽取 canonical + freemium 搜索 | Reader(r.jina.ai) **免费**（rate-limited）；Search(s.jina.ai) 需 key | ✅ Reader+Search+Reranker | ✅ Streamable HTTP |
| **Brave** | 独立索引搜索 + answer | Search $5/1k（含$5/月 free credit）；Answers $4/1k+$5/1M token | ⚠️ Answer 有，**无独立 extract/crawl** | ✅ 8工具 |
| **SerpAPI** | SERP 爬虫代理（100+引擎结构化 API） | Starter $25/月；Developer $75；Production $150；Enterprise=contact-sales | ❌ 纯 SERP，**无 extract/answer** | ✅ |
| **Serper** | 素材不足 | - | - | - |

### 横评要点

- **LLM-friendly 排序**（自带 extract+answer+research）：Tavily ≈ Exa > Jina > Brave > SerpAPI。SerpAPI 是最低层"raw SERP"，对 LLM 不友好，必须配 extract 工具
- **成本天花板 vs 地板**：Jina Reader 免费设定了 extract 成本天花板；Tavily PAYG $0.008/credit 是搜索地板之一
- **统一计费 vs 分端点计费**：Tavily 用统一 credit（最简）；Exa 用 per-endpoint（最细粒度）
- **⚠️ Bing 已弃用信号**：Exa 发布"Migrating from Bing"指南称 Bing Search API deprecated--这对 Octopus 的 `bing_search` 后端是重要警示

---

## 维度 7：免费 / 自托管档

**核心结论：免费/自托管档的天花板是「上游引擎的反爬猫鼠游戏」--无 SLA、结果取决于哪些引擎还没封你 IP。这是 Octopus 现有 bing_search/duckduckgo 后端的根本局限。**

### 7.1 SearXNG--免费自托管 metasearch 事实选择

聚合 Google/Bing/Brave/DDG 等最多 **279 个搜索服务**，249 个引擎模块，提供 **JSON/search API**，可作 LLM/agent 程序化搜索后端。

**关键局限（天花板证据）**：SearXNG 把 bot 流量转发给上游，导致上游 CAPTCHA 或封 IP；**因此强制要求部署 IP rate-limiter/bot-detection 层（需 Valkey/Redis）**。它自带 limiter+captcha 处理这一事实本身就是天花板的证明--无 SLA。

### 7.2 DuckDuckGo 抓取--猫鼠游戏的代码级证据

SearXNG 的 DDG 引擎源码揭示：
- DDG 抓取需 **`vqd` token** 过 bot 防护；无 vqd 请求第二页会被立即封
- **DDG bot blocker 仅基于 IP**；**封禁机制在 2025 Q3/Q4 改变**
- DDG 拒绝 >499 字符的搜索查询--硬上限
- 源码明确标注 fragile、未来可能被 bot-detection 破坏

**这是 Octopus `web_search(DuckDuckGo/urllib)` 和 `bing_search` 后端撞到的实际天花板。**

### 7.4 免费/自托管档的合理定位

- **低成本兜底 / 开发测试**：无 key、无账单
- **不可作生产 SLA 依赖**：上游封禁是结构性问题
- **与付费 API 并存而非替代**：付费作主路径，SearXNG/DDG 作 fallback

Crawl4AI 自托管（75k星，无 key）是免费/自托管**抽取层**的强力候选，与 SearXNG（搜索层）互补。

---

## 维度 8：针对 Octopus（9 个 web 工具待收敛）的重构建议

### 8.1 Octopus 现有 9 工具（从代码库确认）

| 工具 | 实现 | 职责 |
|---|---|---|
| `web_search` | Tools/web_search.py | DuckDuckGo/urllib 搜索摘要 |
| `bing_search` | websearch_tool.py -> WebSearch/web_search/ | cn.bing.com/curl_cffi 搜索摘要 |
| `web_search_deep` | websearch_tool.py -> websearch_agent | 7后端+trafilatura抽取+重排+LLM综合 |
| `web_search_raw` | websearch_tool.py -> websearch_agent | 仅搜索摘要（与 web_search 重复） |
| `web_extract_url` | websearch_tool.py -> websearch_agent | URL->markdown（trafilatura+Playwright回退） |
| `web_fetch` | Tools/web_fetch.py | URL->纯文本（urllib，与 web_extract_url 重复） |
| `http_request` | Tools/http_request.py | 通用 REST API 调用 |
| `browser_action` | Tools/browser_action.py | Playwright 真浏览器交互 |
| `github_search` | websearch_tool.py -> Github_search | GitHub 代码搜索 |

**功能重叠**：搜摘要有 3 个工具（web_search/web_search_raw/bing_search）干同一件事；抓单页有 2 个工具（web_fetch/web_extract_url）重复。

### 8.2 收敛原则（来自维度 1-7 的业界共识）

1. **能力动词分立，但对 Agent 暴露面最小化**（2-3 默认 + opt-in 重型）
2. **search / extract 分离为底层原语**，深度研究作上层编排（不暴露为平级工具）
3. **depth 用参数而非工具表达**（对标 Exa `type` 枚举）
4. **静态优先 + 引擎自动升级 + headless 独立 escape-hatch** 三级抽取阶梯
5. **MCP 化对 Agent 暴露**，适配层注入默认参数（对标 Tavily DEFAULT_PARAMETERS）
6. **付费 API 主路径 + 免费/自托管 fallback**，不依赖免费档作生产 SLA
7. **Bing 后端因 deprecated 风险应降级/替换**

### 8.3 工具收敛清单（9 -> 3 默认 + 2 opt-in + 1 escape-hatch）

| Octopus 现有 | 动作 | 理由 | 归入新层 |
|---|---|---|---|
| `web_search` | **保留合并**为 `web_search`（含 depth 参数 basic/advanced/deep） | Exa 单端点+type 枚举；Tavily search_depth 参数 | L3 默认工具 |
| `web_search_deep` | **拆解**：search/extract 下沉为原语，rerank+synthesize 上移为 `deep_research` 编排 | STORM/GPT-Researcher：编排层不暴露为平级工具 | deep_research 作 L3 opt-in |
| `web_extract_url` + `web_fetch` | **合并**为单一 `web_extract`（URL->markdown） | Tavily Extract/Jina r.jina.ai/Firecrawl scrape/MCP Fetch 全部单一 URL->markdown 范式 | L3 默认工具 |
| `web_search_raw` | **砍掉**（与 web_search 重复） | 业界默认暴露 2-3 工具 | - |
| `bing_search` | **降级为 fallback 后端**（不单独暴露） | Exa 称 Bing deprecated；STORM 多后端单一 retriever 接口 | L1 底层引擎 |
| DuckDuckGo/urllib 后端 | **保留为 fallback 后端**（不单独暴露） | DDG 抓取是猫鼠游戏；SearXNG 多后端聚合 | L1 底层引擎 |
| `browser_action` | **重定位为独立 escape-hatch** `web_interact` | Firecrawl 把 headless 隔离到独立 Interact，非默认抽取器 | L3 opt-in/按需 |
| `http_request` | **保留**（职责独立，调 REST API/Webhook） | 无可替代 | L3 默认/按需 |
| `github_search` | **保留**（单一用途，看使用频率定） | 非 web 检索核心 | L3 按需 |

**收敛后对 Agent 暴露面（对标 Exa/Tavily 的 2 默认工具）：**
- **默认**：`web_search`（带 depth 参数）、`web_extract`（URL->markdown，带 25k token 分块截断）、`http_request`
- **opt-in/按需**：`deep_research`（多步带引用合成，对标 Exa agent_run）、`web_interact`（headless escape-hatch，对标 Firecrawl interact）、`github_search`
- **不暴露**：底层 search/extract 引擎适配器、rerank、多后端选择（适配层内部处理）

### 8.4 三层分层架构图

```
┌─────────────────────────────────────────────────────────────────────────────┐
│  L3  对 Agent 暴露面（DEFAULT_PARAMETERS 注入默认值）                         │
│      目标：2-3 默认 + opt-in 重型（对标 Exa/Tavily MCP 最小暴露哲学）         │
│                                                                              │
│   ┌──────────────┐  ┌──────────────┐  ┌──────────────┐  ┌──────────────┐    │
│   │  web_search  │  │  web_extract │  │ deep_research│  │ web_interact │    │
│   │  (默认)      │  │  (默认)      │  │ (opt-in)     │  │ (opt-in/按需)│    │
│   │  depth:      │  │  URL->markdown│  │ 多步+引用合成│  │ headless     │    │
│   │  basic/adv/  │  │  25k token   │  │ 对标 Exa     │  │ escape-hatch │    │
│   │  deep        │  │  分块截断    │  │  agent_run   │  │ 对标 Firecrawl│   │
│   └──────┬───────┘  └──────┬───────┘  └──────┬───────┘  └──────┬───────┘    │
└──────────┼─────────────────┼─────────────────┼─────────────────┼────────────┘
           │                 │                 │                 │
┌──────────▼─────────────────▼─────────────────▼─────────────────▼────────────┐
│  L2  中间适配层（Agent 不可见；注入默认参数、rerank、引擎选择、编排）          │
│                                                                              │
│   search 适配器        extract 适配器        research 编排器    interact 适配器│
│   ┌────────────┐       ┌────────────┐       ┌────────────┐     ┌──────────┐  │
│   │ depth->后端 │       │ L1静态优先 │       │ STORM 范式 │     │ Playwright│ │
│   │ 映射       │       │ L2引擎选择 │       │ 多视角提问 │     │ session  │ │
│   │ rerank 内联│       │ L3 headless│       │->outline-> │     │ click/   │ │
│   │            │       │  fallback  │       │ synthesize │     │ navigate │ │
│   └─────┬──────┘       └─────┬──────┘       └─────┬──────┘     └────┬─────┘  │
└─────────┼────────────────────┼───────────────────┼─────────────────┼────────┘
          │                    │                   │                 │
┌─────────▼────────────────────▼───────────────────▼─────────────────▼────────┐
│  L1  底层引擎层（可插拔，STORM 单一 retriever 接口模式；Agent 不可见）         │
│                                                                              │
│   搜索引擎后端                    抽取引擎后端                                │
│   ┌─────────────────────┐        ┌──────────────────────────────┐           │
│   │ 付费主路径:         │        │ L1 静态: trafilatura         │           │
│   │  Tavily / Exa       │        │ L2 引擎选择: Jina Reader     │           │
│   │ 免费/fallback:      │        │   (x-engine: curl/browser)   │           │
│   │  SearXNG(聚合)      │        │ L3 headless: Crawl4AI /      │           │
│   │  DuckDuckGo(降级)   │        │   Playwright(web_interact)   │           │
│   │  Bing(弃用风险->降级)│        │ 自托管: Jina Reader OSS      │           │
│   └─────────────────────┘        └──────────────────────────────┘           │
└──────────────────────────────────────────────────────────────────────────────┘
```

### 8.5 落地步骤建议

1. **确认完整 9 工具清单**（从 Octopus 代码库，见 8.1），按 8.3 清单逐个归类保留/合并/砍掉/降级
2. **抽离中间适配层**：把 `web_search_deep` 里的 rerank+synthesize 逻辑移到 L2 编排器，search/extract 下沉为 L1 原语
3. **`web_search` 加 depth 参数**（basic/advanced/deep），砍掉独立的 `web_search_deep` 对 Agent 暴露
4. **合并 `web_extract_url`+`web_fetch`->`web_extract`**，内置 25k token 分块截断 + L1/L2/L3 抽取阶梯
5. **`browser_action` 重定位为 `web_interact` escape-hatch**，明确不在默认抽取路径
6. **Bing 后端降级为 fallback**，主路径切 Tavily 或 Exa（SerpAPI 不推荐--纯 SERP 无 extract）
7. **（可选）MCP 化**：把 L3 暴露面包成 MCP server，用 DEFAULT_PARAMETERS 注入默认值、`?tools=` 控制可见工具集

---

## 与 Octopus 实测的印证点

以下结论与重构前对 Octopus 工具的实测高度吻合，互为佐证：

- 实测发现 `web_search`/`web_search_raw` 重复 -> 调研证实业界根本不这么干，搜索/抽取各只暴露一个
- 实测发现 `web_search_deep` 的 LLM 综合是空摆设（没配 key）、正文抓取看反爬（知乎 40362） -> 调研说深度研究该是上层编排，不该揉进搜索工具暴露给 Agent
- 实测发现 headless 浏览器过不了 Roger Ebert 的 Cloudflare managed challenge -> 调研说 headless 本就该是 escape-hatch 最后一道防线，不是默认抽取器
- 实测问 Bing 抓取天花板 -> 调研给出 Exa 弃用声明 + DDG vqd token 猫鼠游戏的代码级证据

---

## 关键来源索引（按维度）

- **架构/粒度**：`https://docs.tavily.com/agents.md`、`https://exa.ai/docs/reference/exa-mcp.md`、`https://exa.ai/docs/reference/search.md`、`https://docs.firecrawl.dev/ai-onboarding.md`、`https://docs.tavily.com/documentation/mcp.md`
- **search-extract 分离/MCP**：`https://github.com/jina-ai/MCP`、`https://github.com/tavily-ai/tavily-mcp`、`https://github.com/exa-labs/exa-mcp-server`、`https://github.com/mendableai/firecrawl-mcp-server`、`https://github.com/modelcontextprotocol/servers`、`https://github.com/tavily-ai/tavily-python`
- **抓取/反爬**：`https://github.com/unclecode/crawl4ai`、`https://github.com/unclecode/crawl4ai/blob/main/docs/blog/release-v0.8.5.md`、`https://github.com/jina-ai/reader`、`https://github.com/adbar/trafilatura`
- **深度研究**：`https://arxiv.org/abs/2402.14207`、`https://github.com/stanford-oval/storm`、`https://github.com/assafelovic/gpt-researcher`、`https://docs.perplexity.ai/home`
- **付费 API 横评**：`https://tavily.com/pricing`、`https://exa.ai/pricing`、`https://jina.ai/reader/`、`https://brave.com/search/api/`、`https://serpapi.com/pricing`、`https://docs.tavily.com/llms-full.txt`
- **免费/自托管**：`https://github.com/searxng/searxng`、`https://github.com/searxng/searxng/blob/master/searx/engines/duckduckgo.py`

---

*报告完毕。下一步可直接按维度 8 的 8.3/8.5 落地重构。*