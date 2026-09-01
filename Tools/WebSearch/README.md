# web_search

一个自包含的 Bing（`cn.bing.com`）搜索工具，面向本地 Agent 调用。输入搜索词，返回标题 + 链接列表。

## 特性

- 对外只暴露**一个入口函数** `bing_search`，方便移植到 Agent 工具直接调用
- 也支持 **CLI**：`python -m web_search "关键词"`
- **中英文自动识别**：正则检测 CJK 字符，自动切换 Bing 市场（`zh-CN` / `en-US`），也可手动指定
- 结果为 `list[dict]`，每项含 `title`、`link`、`snippet` 三个字段
- **链接保留 Bing 原始跳转形式**（`bing.com/ck/a?...`），不做解码
- 抓不到结果时**抛异常** `NoResultsError`
- **全流程日志**，带 `debug` 开关，默认安静，后期可一键关闭
- 使用 `curl_cffi` 模拟 Chrome TLS 指纹，降低被反爬拦截概率
- 自动翻页以凑够 `num_results` 条结果

## 安装

```bash
pip install -r requirements.txt
```

## 作为函数调用（推荐给 Agent）

```python
from web_search import bing_search

results = bing_search("python 异步教程", num_results=10)
for r in results:
    print(r["title"], r["link"], r["snippet"])
# results: [{"title": "...", "link": "https://cn.bing.com/ck/a?...", "snippet": "..."}, ...]
```

### 参数

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `query` | `str` | 必填 | 搜索词，中/英/混合均可 |
| `num_results` | `int` | `10` | 期望返回条数（>=1），自动翻页凑够 |
| `language` | `str` | `"auto"` | `"auto"` / `"zh"` / `"en"` |
| `timeout` | `float` | `15.0` | 单次请求超时（秒） |
| `proxy` | `str \| None` | `None` | 代理，如 `http://127.0.0.1:7890` |
| `debug` | `bool` | `False` | 开启 DEBUG 日志，记录整个操作行为 |

### 异常

- `ValueError`：`query` 为空或 `num_results < 1`
- `SearchRequestError`：网络 / 状态码 / 超时失败
- `NoResultsError`：搜索成功但无可用结果
- 以上自定义异常均继承自 `WebSearchError`

## 作为 CLI 调用

```bash
# 基本用法（默认 10 条，自动识别中英文）
python -m web_search "python 异步教程"

# 指定条数
python -m web_search "开源大模型" -n 5

# 指定语言
python -m web_search "python tutorial" --lang en

# JSON 输出（方便脚本/管道处理）
python -m web_search "机器学习" -n 3 --json

# 开启调试日志（记录整个请求/解析过程）
python -m web_search "天气" --debug

# 走代理
python -m web_search "github" --proxy http://127.0.0.1:7890
```

## 日志开关

```python
from web_search import configure_logging
configure_logging(debug=True)   # 开启排查
configure_logging(debug=False)  # 关闭（默认，仅 WARNING 及以上）
```

也可在 `bing_search(..., debug=True)` 中就地开启。

## 模块结构

```
web_search/
  __init__.py     # 暴露 bing_search（单一入口）
  searcher.py     # 编排逻辑 + bing_search
  client.py       # curl_cffi 请求 Bing
  parser.py       # BeautifulSoup 解析组织结果
  lang.py         # 中英文检测与市场语言映射
  logger.py       # 日志与 debug 开关
  exceptions.py   # 自定义异常
  cli.py          # 命令行入口
```

## 注意

- 微软已于 2025-08-11 退役官方 Bing Web Search API，本工具通过抓取公开 HTML 页面实现，Bing 页面结构或反爬策略变动时可能需要更新 `parser.py` / `client.py`。
- 请控制调用频率，遵守目标站点的服务条款。