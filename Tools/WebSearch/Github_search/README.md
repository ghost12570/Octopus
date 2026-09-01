# github_search

独立的 GitHub 源码搜索工具，面向本地 Agent 调用。通过 GitHub 官方 **Code Search API** 搜索公开仓库代码，与 `web_search`（Bing 网页搜索）完全解耦、互不依赖。

## 特性

- 对外只暴露**一个入口函数** `github_search_code`
- 也支持 **CLI**：`python -m github_search "query"`
- 使用 GitHub 官方 API，支持完整代码搜索语法（`language:`、`repo:`、`path:` 等）
- 结果为 `list[dict]`，每项含 `title`、`link`、`snippet`、`repo` 四个字段
- 抓不到结果时**抛异常** `NoResultsError`
- **全流程日志**，带 `debug` 开关，默认安静
- **零第三方依赖**，仅使用 Python 标准库

## 前置条件

GitHub 代码搜索**必须认证**。请准备 Personal Access Token：

1. 打开 [GitHub Settings → Developer settings → Personal Access Tokens](https://github.com/settings/tokens)
2. 创建 Classic Token（公开仓库代码搜索无需额外 scope）或 Fine-grained Token（需 Contents: Read）
3. 设置环境变量：

```bash
# Windows PowerShell
$env:GITHUB_TOKEN = "ghp_xxxxxxxx"

# Linux / macOS
export GITHUB_TOKEN=ghp_xxxxxxxx
```

## 安装

无需安装额外包，将 `Github_search` 目录加入 Python 路径即可：

```bash
cd E:\MyTools\Web_Search\Github_search
# 或在 Agent 项目中把 Github_search 目录拷贝/引用进去
```

## 作为函数调用（推荐给 Agent）

```python
from github_search import github_search_code

results = github_search_code("Semaphore language:python repo:python/cpython", num_results=5)
for r in results:
    print(r["title"], r["link"], r["snippet"])
```

### 参数

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `query` | `str` | 必填 | GitHub 代码搜索语法 |
| `num_results` | `int` | `10` | 期望返回条数（>=1），自动翻页 |
| `token` | `str \| None` | `None` | GitHub Token；默认读 `GITHUB_TOKEN` 环境变量 |
| `timeout` | `float` | `15.0` | 单次请求超时（秒） |
| `debug` | `bool` | `False` | 开启 DEBUG 日志 |

### 返回结构

```python
{
    "title": "python/cpython/Lib/asyncio/locks.py",
    "link": "https://github.com/python/cpython/blob/.../locks.py",
    "snippet": "class Semaphore: ...",   # 有 text-match 时为代码片段，否则为 repo/path 描述
    "repo": "python/cpython",
}
```

### 异常

- `ValueError`：`query` 为空或 `num_results < 1`
- `AuthError`：未设置 Token 或认证失败
- `SearchRequestError`：API 请求失败 / 查询被拒绝
- `RateLimitError`：API 速率限制（认证用户约 30 次/分钟）
- `NoResultsError`：搜索成功但无结果

## 作为 CLI 调用

在 `Github_search` 目录下执行：

```bash
python -m github_search "Semaphore language:python" -n 5
python -m github_search "async with repo:aio-libs/aiohttp" --json
python -m github_search "class Semaphore path:asyncio" --debug
python -m github_search "foo" --token ghp_xxx
```

## 查询语法示例

```text
Semaphore language:python                           # 全站搜 Python 文件
repo:python/cpython Semaphore                       # 指定仓库
org:microsoft language:csharp path:/src             # 指定组织 + 路径
"class Semaphore" extension:py                      # 精确短语 + 扩展名
Semaphore language:python NOT path:test             # 排除测试目录
"async with" Semaphore repo:owner/repo              # 组合条件
```

## 日志开关

```python
from github_search import configure_logging
configure_logging(debug=True)   # 开启排查
configure_logging(debug=False)  # 关闭（默认）
```

## 模块结构

```
Github_search/
  github_search/
    __init__.py     # 暴露 github_search_code（单一入口）
    searcher.py     # 编排逻辑 + github_search_code
    client.py       # GitHub API HTTP 客户端
    mapper.py       # API JSON → title/link/snippet/repo
    logger.py       # 日志与 debug 开关
    exceptions.py   # 自定义异常
    cli.py          # 命令行入口
  requirements.txt
  README.md
```

## 与 web_search 的关系

两个工具**完全独立**，无共享代码、无交叉 import：

| 工具 | 用途 | 依赖 |
|---|---|---|
| `web_search` | Bing 网页搜索（文档、新闻、教程） | curl_cffi, beautifulsoup4 |
| `github_search` | GitHub 源码搜索 | 无（标准库） |

Agent 中按需 import 对应工具即可。

## 注意

- GitHub Code Search API 仅索引公开仓库，且有速率限制。
- Token 不要提交到代码仓库；用环境变量或密钥管理。
- 部分查询可能返回 `incomplete_results: true`（GitHub 侧限制），此时结果可能不全。