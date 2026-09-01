# Octopus 工具开发指南

> 本文档面向「为 Octopus 开发新工具」的 AI 与开发者。读完即可按规范新增一个工具并完成注册。

---

## 1. 核心原则

1. **强解耦**：每个工具是独立模块，只依赖标准库 + `Common.debug_log`。重型/可选依赖（playwright、openpyxl、pymupdf 等）必须**惰性导入**（在函数内部 `import`），不得在模块顶层 import，否则未安装该依赖时整个 Octopus 启动失败。
2. **单文件优先，多文件成包**：工具实现 ≤ 1 个文件时，直接放 `Tools/<name>.py`；需要拆分多个文件时，建 `Tools/<name>/` 文件夹，入口统一放在 `Tools/<name>/__init__.py`，外部用 `from Tools.<name> import <func>` 导入。**绝不**把多文件平铺散落在 `Tools/` 根目录。
3. **双重注册**：工具写完必须同时注册到 [MainToolCall.py](MainToolCall.py)（运行时分发）和 [Tools.json](Tools.json)（LLM 可见的工具声明）。只改一边 = 工具无法被调用。
4. **纯函数 + 字符串返回**：工具入口函数返回 `str`（普通文本或 JSON 字符串），不返回 dict/list/对象。失败也返回错误字符串，**不抛异常到外层**（内部 try/except 兜底）。
5. **加注释**：所有函数、关键分支、配置常量必须有注释（项目规范）。

---

## 2. 工具的三层结构

一个完整工具由三部分组成，缺一不可：

| 层 | 文件 | 作用 |
|----|------|------|
| 实现 | `Tools/<name>.py` 或 `Tools/<name>/__init__.py` | 真正干活的函数 |
| 分发 | [Tools/MainToolCall.py](MainToolCall.py) | 按工具名路由到实现函数，做参数校验 |
| 声明 | [Tools/Tools.json](Tools.json) | 告诉 LLM 有这个工具、参数 schema 是什么 |

另外，**改变文件系统状态的工具**还要登记到 [SessionManage/FileCheckpoint.py](../SessionManage/FileCheckpoint.py) 的工具集合（见第 6 节）。

---

## 3. 编写工具实现

### 3.1 单文件工具模板

以 `pdf_extract.py` 为范本，一个标准工具长这样：

```python
"""<工具名>工具

<一两句说明：做什么、与其它工具的关系、依赖>
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

from Common.debug_log import debug

# 配置常量必须有注释
MAX_TEXT_CHARS = 30000  # 返回正文最大字符数，防止撑爆上下文


def _error(message: str) -> str:
    """统一的错误返回：debug 记录 + 返回 JSON 错误字符串。"""
    debug(f"<工具名>: {message}", "error")
    return json.dumps({"ok": False, "error": message}, ensure_ascii=False)


def <tool_name>(
    path: str,
    page_from: int = 1,
    page_to: Optional[int] = None,
) -> str:
    """<功能说明>。<参数是 1-based / 闭区间等约定写清楚。>"""
    # 1. 参数校验：空值、类型、范围，校验失败走 _error
    if not isinstance(path, str) or not path.strip():
        return _error("path 不能为空")
    file_path = Path(path.strip().strip('"').strip("'")).expanduser()
    if not file_path.is_file():
        return _error(f"文件不存在: {file_path}")

    # 2. 惰性导入可选依赖
    try:
        import fitz  # PyMuPDF
    except ImportError:
        return _error("未安装 PyMuPDF（pip install pymupdf）")

    # 3. 核心逻辑，try/except 兜底
    try:
        result = {"ok": True, "text": "...", "path": str(file_path)}
        return json.dumps(result, ensure_ascii=False)
    except Exception as e:
        return _error(f"处理失败: {e}")
```

**要点**：
- 入口函数返回值统一是 `str`。结构化结果用 `json.dumps(result, ensure_ascii=False)`。
- 路径参数：`Path(p).expanduser()`，相对路径由调用方（LoopTask 工作目录）决定。
- 所有异常在工具内部捕获，转成错误字符串返回，**不让异常冒泡到 MainToolCall/LoopTask**。
- 用 `debug(msg, "error"/"warning"/"info")` 记日志，不要 `print`（Agent 子进程无交互式 stdout）。

### 3.2 多文件工具（成包）

当工具实现复杂（如 [DocumentConverter](DocumentConverter/)、[WebSearch](WebSearch/)）：

```
Tools/
  DocumentConverter/
    __init__.py        # 入口：导出 convert_document
    converter.py       # 实现细节
    test_converter.py  # 测试
```

- `__init__.py` 暴露对外入口函数：`from Tools.DocumentConverter import convert_document`。
- 外部（MainToolCall）只 import `__init__` 暴露的函数，不碰内部模块。
- 复杂逻辑拆到子模块，入口函数做参数校验 + 调度。

---

## 4. 注册到 MainToolCall.py

打开 [Tools/MainToolCall.py](MainToolCall.py)，做两件事：

### 4.1 顶部 import

```python
from Tools.pdf_extract import pdf_extract
```

放在已有的 `from Tools.xxx import xxx` 列表里，按字母序或就近放。

### 4.2 在 `Tool_Execute` 函数里加分发分支

`Tool_Execute` 是一个长 `if/elif` 链，按 `name` 路由。在 `else: return f"未知函数名 {name}"` **之前**加你的分支：

```python
    # ---- PDF 文本抽取 ----
    elif name == "pdf_extract":
        path = arguments.get("path")
        if not isinstance(path, str) or not path.strip():
            return "Error in FunctionCall: pdf_extract 缺少 path 参数"
        debug(f"正在执行 pdf_extract，path={path}")
        return pdf_extract(
            path=path,
            page_from=arguments.get("page_from", 1),
            page_to=arguments.get("page_to"),
        )
```

**要点**：
- 分发分支负责从 `arguments`（dict）取参 + 基本类型校验，校验失败返回 `"Error in FunctionCall: ..."` 字符串。
- 复杂校验/业务逻辑放工具实现函数里，分发分支只做取参和简单类型守卫。
- `name ==` 的字符串必须和 [Tools.json](Tools.json) 里的 `function.name` **完全一致**。
- 每个分支加 `debug(f"正在执行 xxx，...")` 便于追踪。

### 4.3 注意：少数工具有「特殊处理」，不走标准分发

以下工具在 [SessionManage/LoopTask.py](../SessionManage/LoopTask.py) 的 `__execute_tools` 里有**独立的执行分支**，不在 `main_tool_call` 里：

- `ask_user_question` — 走 UI 结构化问答通道（`QuestionRequest`/`QuestionResponse`）。
- `run_bash_command` — 支持 `on_output` 回调实时流式输出到 UI，支持 `cancel_event` 取消。
- `convert_document` — 支持 `on_progress` 回调 + 可中断执行。
- `take_screenshot` — 成功后自动把截图注入下一轮视觉输入。

**新工具默认走标准分发（`main_tool_call([tc])`），不要随便加特殊分支。** 只有需要「实时流式输出」「可中断」「执行后注入额外上下文」时才考虑，且必须改 LoopTask 的 `__execute_tools`，并在此处说明。

---

## 5. 注册到 Tools.json

[Tools.json](Tools.json) 是 LLM 看到的工具声明，结构为 `{"TOOLS": [ {工具定义}, ... ]}`。在 `TOOLS` 数组末尾追加：

```json
{
    "type": "function",
    "function": {
        "name": "pdf_extract",
        "description": "从本地 PDF 抽取文本与元数据，不转换格式。优先 PyMuPDF，回退 pypdf。支持按页范围抽取。",
        "parameters": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "PDF 文件路径。"
                },
                "page_from": {
                    "type": "integer",
                    "description": "起始页（1-based，闭区间），默认 1。",
                    "default": 1
                },
                "page_to": {
                    "type": "integer",
                    "description": "结束页（1-based，闭区间），不传则到末页。"
                }
            },
            "required": ["path"]
        }
    }
}
```

**要点**：
- `name` 必须和 MainToolCall 分支的 `name ==` 完全一致。
- `description` 是 LLM 决定是否调用本工具的唯一依据，**要写清楚：做什么、适用场景、与相似工具的区别、关键约定**（如 1-based/闭区间）。写得越准，模型调用越准。
- 每个参数都要有 `description`；有默认值的写 `default`；必填的放进 `required`。
- `enum` 类型参数（如 edit_file 的 mode）把可选值列全。
- JSON 末尾逗号要小心，改完用 `python -c "import json; json.load(open('Tools/Tools.json',encoding='utf-8'))"` 校验合法性。

---

## 6. 改文件系统的工具：登记到 FileCheckpoint

如果工具会**修改、创建、删除文件**（写操作），除了第 4、5 步，还要登记到 [SessionManage/FileCheckpoint.py](../SessionManage/FileCheckpoint.py) 的工具集合，否则 `/undo` 无法回退：

```python
MUTATE_TOOLS = {
    "create_file",
    "edit_file",
    "multi_edit_file",
    "rename_file",
    "delete_file",
}

OPAQUE_TOOLS = {
    "run_bash_command",
    "convert_document",
    "apply_patch",
    "python_exec",
    # ...
}
```

- **`MUTATE_TOOLS`**：结构化写文件工具（路径可从参数推断），`capture_before_mutation` 会在执行前快照，支持 `/undo` 精确回退。新增这类工具时，还要在 `capture_before_mutation` 里补对应分支（按 tool_name 处理 path 字段）。
- **`OPAQUE_TOOLS`**：可能改文件但无法自动回退的工具（bash、python_exec 等），只记录一条「不可回退」标记。
- **纯读类工具**（read_file、grep、web_search 等）**不登记**，无需回退。

此外，权限系统按工具名判定危险等级（见 [Common/permission_mode.py](../Common/permission_mode.py) 及 [SessionManage/LoopTask.py](../SessionManage/LoopTask.py) 的 `DESTRUCTIVE_TOOLS`）：
- `DESTRUCTIVE_TOOLS = OPAQUE_TOOLS | MUTATE_TOOLS | {"http_request", "memory_store"}`
- **auto 模式下这些工具会弹权限确认框**；纯读工具直接放行。
- 新增破坏性工具若已在 MUTATE/OPAQUE 集合里，自动被权限系统覆盖；否则需在 LoopTask 的 `DESTRUCTIVE_TOOLS` 显式补上。

---

## 7. 可选依赖

用到非标准库依赖时：

1. 在根目录 [requirements.txt](../requirements.txt) 里追加，注明归属工具：
   ```
   # <工具名>
   pymupdf>=1.24.0
   ```
   > 全部 Python 依赖统一收在根 `requirements.txt`，按工具分组；不再在 `Tools/` 下放零散的 requirements 文件。
2. 实现代码里**惰性导入**（函数内 import），导入失败返回带安装指引的错误字符串（见 3.1）。
3. 不要让缺依赖导致主程序启动失败。

---

## 8. 自查清单（开发完成逐项确认）

- [ ] 实现文件放在 `Tools/<name>.py` 或 `Tools/<name>/__init__.py`（多文件成包）
- [ ] 入口函数返回 `str`，失败返回错误字符串，不抛异常到外层
- [ ] 可选依赖惰性导入，缺依赖返回安装指引
- [ ] 函数、关键分支、配置常量都有注释
- [ ] [MainToolCall.py](MainToolCall.py) 顶部 import + `Tool_Execute` 加分发分支，`name` 与 Tools.json 一致
- [ ] [Tools.json](Tools.json) 追加工具声明，`description` 写清楚，`required` 正确，JSON 合法
- [ ] 写文件工具登记到 [FileCheckpoint.py](../SessionManage/FileCheckpoint.py) 的 MUTATE_TOOLS/OPAQUE_TOOLS，破坏性工具确认被 DESTRUCTIVE_TOOLS 覆盖
- [ ] 可选依赖写入根 [requirements.txt](../requirements.txt)（注明归属工具）
- [ ] 用 `python -m py_compile Tools/<name>.py` 和 `python -c "import json; json.load(open('Tools/Tools.json',encoding='utf-8'))"` 校验
- [ ] 端到端跑一遍：让 AI 调用该工具，确认能触发、参数正确、结果回传、（写工具）/undo 能回退

---

## 9. 现有工具速查

当前已注册 31 个工具（见 [Tools.json](Tools.json)）：

- **文件**：create_file, read_file, edit_file, multi_edit_file, rename_file, delete_file, list_dir, glob_search, grep_search, apply_patch
- **执行**：run_bash_command, python_exec, process_manage
- **搜索/网络**：web_fetch, web_search, web_search_deep, web_search_raw, web_extract_url, bing_search, github_search
- **文档/数据**：pdf_extract, spreadsheet, convert_document, ocr_image
- **Git/HTTP**：git_ops, http_request
- **交互/系统**：ask_user_question, todo_write, take_screenshot, browser_action, memory_store

新增工具前先看是否有相似的，优先复用/扩展而非重复造轮子。