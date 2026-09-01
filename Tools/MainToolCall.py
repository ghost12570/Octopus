import json

from Tools.rename_file import rename_file
from Tools.read_file import read_file
from Tools.edit_file import edit_file
from Tools.multi_edit_file import multi_edit_file
from Tools.create_file import create_file
from Tools.delete_file import safe_delete_file
from Tools.bash_cmd import run_bash_command_tool
from Tools.grep_tool import grep_search
from Tools.glob_tool import glob_search
from Tools.list_dir import list_dir
from Tools.todo_write import todo_write
from Tools.web_fetch import web_fetch
from Tools.bing_search_tool import (
    bing_web_search,
    github_code_search,
)
from Tools.ask_user_question import ask_user_question
from Tools.screenshot import take_screenshot
from Tools.http_request import http_request
from Tools.python_exec import python_exec
from Tools.apply_patch import apply_patch
from Tools.memory_store import memory_store
from Tools.process_manage import process_manage
from Tools.pdf_extract import pdf_extract
from Tools.spreadsheet import spreadsheet
from Tools.browser_action import browser_action
from Tools.ocr_image import ocr_image
from Tools.git_ops import git_ops
from SessionManage.FileCheckpoint import MUTATE_TOOLS, capture_before_mutation
from Common.debug_log import debug
    
def _extract_function_call(tool_item):
    """
    从工具调用项中提取函数调用信息（函数名、参数、调用ID）。
    支持 SDK 对象（有 .function 属性）和原始字典两种格式。
    返回 (function_call_dict, error) 元组，出错时 error 为错误描述字符串。
    """
    # 处理 SDK 对象格式（如 OpenAI/Anthropic 的 tool_call 对象）
    if hasattr(tool_item, "function"):
        func_obj = getattr(tool_item, "function")
        return {
            "id": getattr(tool_item, "id", None),
            "name": getattr(func_obj, "name", None),
            "arguments": getattr(func_obj, "arguments", None),
        }, None

    # 处理原始字典格式
    if isinstance(tool_item, dict):
        function = tool_item.get("function")
        if not isinstance(function, dict):
            return None, "Error in FunctionCall: tools 字典缺少 function"
        return {
            "id": tool_item.get("id"),
            "name": function.get("name"),
            # arguments 和 parameters 兼容两种常见字段名
            "arguments": function.get("arguments") or function.get("parameters"),
        }, None

    return None, "Error in FunctionCall: 未知 tools 元素类型"


def Tool_Execute(function_call_dict, pipe_conn=None):
    """
    根据函数名分发到对应的工具执行函数，并返回执行结果。
    支持的工具：rename_file, read_file, edit_file, create_file, delete_file,
               run_bash_command, grep_search, glob_search。
    """
    name = function_call_dict.get("name")
    arguments = function_call_dict.get("arguments")

    # 如果 arguments 是 JSON 字符串，先反序列化为字典
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except json.JSONDecodeError:
            return "Error in FunctionCall: function.arguments 不是合法 JSON"

    if not isinstance(arguments, dict):
        return "Error in FunctionCall: arguments 必须是字典"

    # ---- 拦截并分发 MCP 动态工具 ----
    if isinstance(name, str) and name.startswith("mcp__"):
        parts = name.split("__", 2)
        if len(parts) >= 3:
            server_name, real_tool_name = parts[1], parts[2]
            try:
                from MCP.MCPClientManager import mcp_manager
                debug(f"正在通过 MCPClientManager 路由并调用工具: {real_tool_name} (服务器: {server_name})")
                return mcp_manager.execute_tool(server_name, real_tool_name, arguments)
            except Exception as e:
                return f"Error executing MCP tool: {e}"
        else:
            return f"Error: MCP 动态工具名称格式错误: {name}"

    # 写文件工具：执行前写入会话检查点，供 /undo 回退。
    if name in MUTATE_TOOLS:
        try:
            capture_before_mutation(name, arguments)
        except Exception as exc:
            debug(f"文件检查点捕获失败({name}): {exc}", "warning")

    # ---- 文件重命名 ----
    if name == "rename_file":
        debug("正在执行 rename_file 函数...")
        path = arguments.get("path")
        new_name = arguments.get("new_name")
        if not path or not new_name:
            return "Error in FunctionCall: rename_file 缺少 path 或 new_name 参数"

        # note = input("是否允许重命名文件？(y/n): ")
        # if note.lower() == "y":
        return rename_file(path, new_name)
        # return "取消调用 rename_file 函数"

    # ---- 读取文件内容 ----
    elif name == "read_file":
        file_path = arguments.get("path")
        debug(f"正在执行 read_file操作， 被操作文件: {file_path}, line_range: {arguments.get('line_range')}")
        line_range = arguments.get("line_range")
        if not file_path:
            return "Error in FunctionCall: read_file 缺少 path 参数"
        if line_range is not None:
            # line_range 必须是 [start, end] 格式的列表
            if not isinstance(line_range, list) or len(line_range) != 2:
                return "Error in FunctionCall: read_file 的 line_range 必须是包含两个整数的列表"
            try:
                line_range = (int(line_range[0]), int(line_range[1]))
            except ValueError:
                return "Error in FunctionCall: read_file 的 line_range 必须包含整数"
        return read_file(file_path, line_range)

    # ---- 编辑文件（替换/插入） ----
    elif name == "edit_file":
        file_path = arguments.get("path")
        mode = arguments.get("mode")          # "replace" 或 "insert"
        new_str = arguments.get("new_str")    # 替换/插入的新内容
        old_str = arguments.get("old_str")    # replace 模式：被替换的旧内容
        anchor_str = arguments.get("anchor_str")  # insert 模式：锚定字符串

        if not file_path:
            return "Error in FunctionCall: edit_file 缺少 path 参数"
        if mode not in {"replace", "insert"}:
            return "Error in FunctionCall: edit_file 的 mode 必须是 replace 或 insert"
        if new_str is None:
            return "Error in FunctionCall: edit_file 缺少 new_str 参数"

        if mode == "replace" and old_str is None:
            return "Error in FunctionCall: edit_file 的 replace 模式缺少 old_str 参数"
        if mode == "insert" and anchor_str is None:
            return "Error in FunctionCall: edit_file 的 insert 模式缺少 anchor_str 参数"
        debug(f"正在执行 edit_file 函数，参数：path: {file_path}, mode: {mode}, new_str: {new_str}, old_str: {old_str}, anchor_str: {anchor_str}")
        return edit_file(
            path=file_path,
            mode=mode,
            new_str=new_str,
            old_str=old_str,
            anchor_str=anchor_str,
        )

    # ---- 批量多处编辑同一文件（原子性）----
    elif name == "multi_edit_file":
        file_path = arguments.get("path")
        edits = arguments.get("edits")  # 编辑项列表，按顺序应用

        if not file_path:
            return "Error in FunctionCall: multi_edit_file 缺少 path 参数"
        if not isinstance(edits, list) or len(edits) == 0:
            return "Error in FunctionCall: multi_edit_file 的 edits 必须是非空列表"

        debug(f"正在执行 multi_edit_file 函数，path: {file_path}, edits 数量: {len(edits)}")
        return multi_edit_file(path=file_path, edits=edits)

    # ---- 创建新文件 ----
    elif name == "create_file":
        file_path = arguments.get("path")
        content = arguments.get("content")

        if not file_path:
            return "Error in FunctionCall: create_file 缺少 path 参数"
        if content is None:
            return "Error in FunctionCall: create_file 缺少 content 参数"

        return create_file(file_path, content)

    # ---- 删除文件/目录 ----
    elif name == "delete_file":
        file_path = arguments.get("path")
        ask_confirmation = arguments.get("ask_confirmation", True)  # 是否询问确认
        allow_dir = arguments.get("allow_dir", False)               # 是否允许删除目录
        dry_run = arguments.get("dry_run", False)                   # 仅预览不实际删除

        if not file_path:
            return "Error in FunctionCall: delete_file 缺少 path 参数"

        return safe_delete_file(
            file_path=file_path,
            ask_confirmation=ask_confirmation,
            allow_dir=allow_dir,
            dry_run=dry_run,
        )

    # ---- 列目录 ----
    elif name == "list_dir":
        dir_path = arguments.get("path", ".")              # 目标目录，默认当前目录
        mode = arguments.get("mode", "flat")               # flat=仅本层 / tree=递归树
        max_depth = arguments.get("max_depth", 3)          # tree 模式最大递归深度
        max_entries = arguments.get("max_entries", 2000)   # 最大返回条目数
        show_hidden = arguments.get("show_hidden", True)   # 是否包含隐藏文件

        if not isinstance(dir_path, str):
            return "Error in FunctionCall: list_dir 的 path 必须是字符串"
        if mode not in {"flat", "tree"}:
            return "Error in FunctionCall: list_dir 的 mode 必须是 flat 或 tree"

        try:
            result = list_dir(
                path=dir_path,
                mode=mode,
                max_depth=max_depth,
                max_entries=max_entries,
                show_hidden=show_hidden,
            )
        except Exception as e:
            return f"Error in FunctionCall: list_dir 执行异常: {e}"

        # list_dir 返回字典（含 text/entries 等字段），统一序列化为 JSON 字符串，
        # 使本分发函数的返回类型与其他工具保持一致（均为 str）
        try:
            return json.dumps(result, ensure_ascii=False)
        except (TypeError, ValueError) as e:
            return f"Error in FunctionCall: list_dir 结果序列化失败: {e}"

    # ---- 执行 Bash 命令 ----
    elif name == "run_bash_command":
        command = arguments.get("command")
        timeout = arguments.get("timeout", 60)          # 超时时间（秒）
        cwd = arguments.get("cwd")                      # 工作目录
        env = arguments.get("env")                      # 环境变量

        if not isinstance(command, str) or not command.strip():
            return "Error in FunctionCall: run_bash_command 缺少 command 参数或 command 为空"

        try:
            timeout = int(timeout)
        except (TypeError, ValueError):
            return "Error in FunctionCall: run_bash_command 的 timeout 必须是整数"

        if cwd is not None and not isinstance(cwd, str):
            return "Error in FunctionCall: run_bash_command 的 cwd 必须是字符串"

        if env is not None and not isinstance(env, dict):
            return "Error in FunctionCall: run_bash_command 的 env 必须是字典"

        return run_bash_command_tool(
            {
                "command": command,
                "timeout": timeout,
                "cwd": cwd,
                "env": env,
            }
        )

    # ---- grep 文本搜索 ----
    elif name == "grep_search":
        pattern = arguments.get("pattern")
        path = arguments.get("path", ".")
        ignore_case = arguments.get("ignore_case", False)
        max_results = arguments.get("max_results", 200)  # 最大返回结果数

        if not isinstance(pattern, str) or not pattern.strip():
            return "Error in FunctionCall: grep_search 缺少 pattern 参数或 pattern 为空"

        if not isinstance(path, str):
            return "Error in FunctionCall: grep_search 的 path 必须是字符串"

        if not isinstance(ignore_case, bool):
            return "Error in FunctionCall: grep_search 的 ignore_case 必须是布尔值"

        try:
            max_results = int(max_results)
        except (TypeError, ValueError):
            return "Error in FunctionCall: grep_search 的 max_results 必须是整数"
        return grep_search(
            pattern=pattern,
            path=path,
            ignore_case=ignore_case,
            max_results=max_results,
        )

    # ---- glob 文件模式匹配 ----
    elif name == "glob_search":
        pattern = arguments.get("pattern")
        path = arguments.get("path", ".")
        recursive = arguments.get("recursive", True)      # 是否递归搜索子目录
        max_results = arguments.get("max_results", 500)   # 最大返回结果数

        if not isinstance(pattern, str) or not pattern.strip():
            return "Error in FunctionCall: glob_search 缺少 pattern 参数或 pattern 为空"

        if not isinstance(path, str):
            return "Error in FunctionCall: glob_search 的 path 必须是字符串"

        if not isinstance(recursive, bool):
            return "Error in FunctionCall: glob_search 的 recursive 必须是布尔值"

        try:
            max_results = int(max_results)
        except (TypeError, ValueError):
            return "Error in FunctionCall: glob_search 的 max_results 必须是整数"

        return glob_search(
            pattern=pattern,
            path=path,
            recursive=recursive,
            max_results=max_results,
        )

    # ---- 任务清单（规划/跟踪子任务）----
    elif name == "todo_write":
        todos = arguments.get("todos")  # 任务列表（整体覆盖）

        if not isinstance(todos, list) or len(todos) == 0:
            return "Error in FunctionCall: todo_write 的 todos 必须是非空列表"

        debug(f"正在执行 todo_write 函数，更新任务清单（共 {len(todos)} 项）")
        return todo_write(todos=todos)

    # ---- 抓取网页内容 ----
    elif name == "web_fetch":
        url = arguments.get("url")
        prompt = arguments.get("prompt", "")  # 可选，说明抓取目的
        use_proxy = arguments.get("use_proxy", False)

        if not isinstance(url, str) or not url.strip():
            return "Error in FunctionCall: web_fetch 缺少 url 参数或 url 为空"

        debug(f"正在执行 web_fetch 函数，url: {url}, use_proxy: {use_proxy}")
        return web_fetch(url=url.strip(), prompt=prompt or "", use_proxy=use_proxy)

    # ---- Bing 网页搜索 (Tools/WebSearch/web_search) ----
    elif name == "bing_search":
        query = arguments.get("query")
        num_results = arguments.get("num_results", 10)
        language = arguments.get("language", "auto")
        proxy = arguments.get("proxy", "")
        use_proxy = arguments.get("use_proxy", False)

        if not isinstance(query, str) or not query.strip():
            return "Error in FunctionCall: bing_search 缺少 query 参数或 query 为空"

        try:
            num_results = int(num_results)
        except (TypeError, ValueError):
            return "Error in FunctionCall: bing_search 的 num_results 必须是整数"

        debug(f"正在执行 bing_search 函数，query: {query}, use_proxy: {use_proxy}")
        return bing_web_search(
            query=query.strip(),
            num_results=num_results,
            language=language or "auto",
            proxy=proxy or "",
            use_proxy=use_proxy,
        )

    # ---- GitHub 源码搜索 (Tools/WebSearch/Github_search) ----
    elif name == "github_search":
        query = arguments.get("query")
        num_results = arguments.get("num_results", 10)
        token = arguments.get("token", "")
        use_proxy = arguments.get("use_proxy", False)

        if not isinstance(query, str) or not query.strip():
            return "Error in FunctionCall: github_search 缺少 query 参数或 query 为空"

        try:
            num_results = int(num_results)
        except (TypeError, ValueError):
            return "Error in FunctionCall: github_search 的 num_results 必须是整数"

        debug(f"正在执行 github_search 函数，query: {query}, use_proxy: {use_proxy}")
        return github_code_search(
            query=query.strip(),
            num_results=num_results,
            token=token or "",
            use_proxy=use_proxy,
        )

    # ---- 向用户提出结构化问题 ----
    elif name == "ask_user_question":
        questions = arguments.get("questions")  # 问题列表

        if not isinstance(questions, list) or len(questions) == 0:
            return "Error in FunctionCall: ask_user_question 的 questions 必须是非空列表"

        debug(f"正在执行 ask_user_question 函数，共 {len(questions)} 个问题")
        return ask_user_question(questions=questions)

    # ---- 屏幕截图（全屏或指定矩形区域）----
    elif name == "take_screenshot":
        x = arguments.get("x")
        y = arguments.get("y")
        width = arguments.get("width")
        height = arguments.get("height")
        output_path = arguments.get("output_path")
        overwrite = arguments.get("overwrite", False)

        debug(
            "正在执行 take_screenshot，"
            f"region=({x}, {y}, {width}, {height}), output_path={output_path or '自动'}"
        )
        return take_screenshot(
            x=x,
            y=y,
            width=width,
            height=height,
            output_path=output_path,
            overwrite=overwrite,
        )

    # ---- PDF / Word / Markdown / PowerPoint 文档格式转换 ----
    elif name == "convert_document":
        input_path = arguments.get("input_path")
        output_format = arguments.get("output_format")
        output_path = arguments.get("output_path")
        overwrite = arguments.get("overwrite", False)
        timeout = arguments.get("timeout", 300)

        if not isinstance(input_path, str) or not input_path.strip():
            return "Error in FunctionCall: convert_document 缺少 input_path 参数或参数为空"
        if not isinstance(output_format, str) or not output_format.strip():
            return "Error in FunctionCall: convert_document 缺少 output_format 参数或参数为空"
        if output_path is not None and not isinstance(output_path, str):
            return "Error in FunctionCall: convert_document 的 output_path 必须是字符串"
        if not isinstance(overwrite, bool):
            return "Error in FunctionCall: convert_document 的 overwrite 必须是布尔值"
        if isinstance(timeout, bool):
            return "Error in FunctionCall: convert_document 的 timeout 必须是整数"
        try:
            timeout = int(timeout)
        except (TypeError, ValueError):
            return "Error in FunctionCall: convert_document 的 timeout 必须是整数"

        # 惰性导入，避免未安装 Docling 等可选依赖时影响主程序启动。
        from Tools.DocumentConverter import convert_document

        debug(
            f"正在执行 convert_document，输入: {input_path}，"
            f"输出格式: {output_format}，输出路径: {output_path or '自动'}"
        )
        return convert_document(
            input_path=input_path,
            output_format=output_format,
            output_path=output_path,
            overwrite=overwrite,
            timeout=timeout,
        )

    # ---- 通用 HTTP / API 请求 ----
    elif name == "http_request":
        url = arguments.get("url")
        if not isinstance(url, str) or not url.strip():
            return "Error in FunctionCall: http_request 缺少 url 参数"
        debug(f"正在执行 http_request，method={arguments.get('method', 'GET')} url={url}")
        return http_request(
            url=url,
            method=arguments.get("method", "GET") or "GET",
            headers=arguments.get("headers"),
            params=arguments.get("params"),
            body=arguments.get("body"),
            json_body=arguments.get("json_body"),
            timeout=arguments.get("timeout", 30),
            follow_redirects=bool(arguments.get("follow_redirects", True)),
        )

    # ---- Python 代码执行 ----
    elif name == "python_exec":
        code = arguments.get("code")
        if not isinstance(code, str) or not code.strip():
            return "Error in FunctionCall: python_exec 缺少 code 参数"
        debug("正在执行 python_exec")
        return python_exec(
            code=code,
            cwd=arguments.get("cwd"),
            timeout=arguments.get("timeout", 30),
            stdin=arguments.get("stdin", "") or "",
        )

    # ---- 应用 unified diff 补丁 ----
    elif name == "apply_patch":
        patch = arguments.get("patch")
        if not isinstance(patch, str) or not patch.strip():
            return "Error in FunctionCall: apply_patch 缺少 patch 参数"
        debug("正在执行 apply_patch")
        return apply_patch(
            patch=patch,
            cwd=arguments.get("cwd", ".") or ".",
            dry_run=bool(arguments.get("dry_run", False)),
        )

    # ---- 跨会话持久记忆 ----
    elif name == "memory_store":
        action = arguments.get("action")
        if not isinstance(action, str) or not action.strip():
            return "Error in FunctionCall: memory_store 缺少 action 参数"
        debug(f"正在执行 memory_store，action={action}")
        return memory_store(
            action=action,
            content=arguments.get("content", "") or "",
            memory_id=arguments.get("memory_id", "") or "",
            query=arguments.get("query", "") or "",
            tags=arguments.get("tags"),
            namespace=arguments.get("namespace", "default") or "default",
            limit=arguments.get("limit", 20),
        )

    # ---- 后台进程管理 ----
    elif name == "process_manage":
        action = arguments.get("action")
        if not isinstance(action, str) or not action.strip():
            return "Error in FunctionCall: process_manage 缺少 action 参数"
        debug(f"正在执行 process_manage，action={action}")
        return process_manage(
            action=action,
            command=arguments.get("command", "") or "",
            process_id=arguments.get("process_id", "") or "",
            cwd=arguments.get("cwd"),
            timeout=arguments.get("timeout", 0) or 0,
            wait_seconds=arguments.get("wait_seconds", 0) or 0,
            pattern=arguments.get("pattern", "") or "",
        )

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

    # ---- CSV / Excel 表格 ----
    elif name == "spreadsheet":
        action = arguments.get("action")
        path = arguments.get("path")
        if not isinstance(action, str) or not action.strip():
            return "Error in FunctionCall: spreadsheet 缺少 action 参数"
        if not isinstance(path, str) or not path.strip():
            return "Error in FunctionCall: spreadsheet 缺少 path 参数"
        debug(f"正在执行 spreadsheet，action={action} path={path}")
        return spreadsheet(
            action=action,
            path=path,
            sheet=arguments.get("sheet", "") or "",
            filter_column=arguments.get("filter_column", "") or "",
            filter_value=arguments.get("filter_value", "") or "",
            row=arguments.get("row", 0) or 0,
            column=arguments.get("column", "") or "",
            value=arguments.get("value"),
            max_rows=arguments.get("max_rows", 50),
        )

    # ---- Playwright 浏览器交互 ----
    elif name == "browser_action":
        action = arguments.get("action")
        if not isinstance(action, str) or not action.strip():
            return "Error in FunctionCall: browser_action 缺少 action 参数"
        debug(f"正在执行 browser_action，action={action}")
        return browser_action(
            action=action,
            url=arguments.get("url", "") or "",
            selector=arguments.get("selector", "") or "",
            text=arguments.get("text", "") or "",
            script=arguments.get("script", "") or "",
            key=arguments.get("key", "") or "",
            wait_ms=arguments.get("wait_ms", 0) or 0,
            headless=bool(arguments.get("headless", True)),
            screenshot_path=arguments.get("screenshot_path", "") or "",
        )

    # ---- 图片 OCR ----
    elif name == "ocr_image":
        path = arguments.get("path")
        if not isinstance(path, str) or not path.strip():
            return "Error in FunctionCall: ocr_image 缺少 path 参数"
        debug(f"正在执行 ocr_image，path={path}")
        return ocr_image(
            path=path,
            lang=arguments.get("lang", "eng") or "eng",
            engine=arguments.get("engine", "auto") or "auto",
        )

    # ---- 结构化 Git 操作（白名单 + 危险操作拦截）----
    elif name == "git_ops":
        action = arguments.get("action")
        if not isinstance(action, str) or not action.strip():
            return "Error in FunctionCall: git_ops 缺少 action 参数"
        debug(f"正在执行 git_ops，action={action}")
        # 详细参数校验（timeout/max_count/files/staged 等）由 git_ops 内部完成，
        # 此处仅取参 + action 非空校验，保持与 solidworks/process_manage 分支一致 of 风格。
        return git_ops(
            action=action,
            path=arguments.get("path", "."),
            message=arguments.get("message", ""),
            files=arguments.get("files"),
            ref=arguments.get("ref", ""),
            staged=arguments.get("staged", False),
            max_count=arguments.get("max_count", 20),
            timeout=arguments.get("timeout", 60),
        )

    # ---- 注册一次性定时器 ----
    elif name == "create_timer":
        delay_seconds = arguments.get("delay_seconds")
        prompt = arguments.get("prompt")
        if delay_seconds is None or not prompt:
            return "Error in FunctionCall: create_timer 缺少必要的 delay_seconds 或 prompt 参数"
        from Tools.create_timer import create_timer
        return create_timer(delay_seconds, prompt, pipe_conn)

    # ---- 发送桌面通知 ----
    elif name == "send_notification":
        title = arguments.get("title")
        message = arguments.get("message")
        if not title or not message:
            return "Error in FunctionCall: send_notification 缺少必要的 title 或 message 参数"
        from Tools.send_notification import send_notification
        return send_notification(title, message)

    else:
        return f"Error in FunctionCall: 未知函数名 {name}"


def main_tool_call(tool_items, pipe_conn=None):
    """
    主入口：接收批量工具调用列表，逐个提取函数信息并执行。
    支持批量工具调用（如 OpenAI 的多个 tool_calls）。
    返回单个结果或结果列表。
    """
    results = []
    for tool_item in tool_items:  # 遍历每个工具调用项，支持批量调用
        function_call, error = _extract_function_call(tool_item)
        if error:
            result = error
            tool_call_id = None
            function_name = None
        else:
            result = Tool_Execute(function_call, pipe_conn)
            # 限制打印长度，避免输出过长刷屏
            result_str = str(result)
            if len(result_str) > 100:
                debug(f"工具执行结果（太长已截断，共 {len(result_str)} 字符）：{result_str[:500]}...已截断，共 {len(result_str)} 字符）")
            else:
                debug(f"工具执行结果:{result_str}")
            tool_call_id = function_call.get("id")
            function_name = function_call.get("name")

        results.append(
            {
                "tool_call_id": tool_call_id,
                "name": function_name,
                "result": result,
            }
        )

    # 如果只有一个工具调用，直接返回结果值；否则返回完整列表
    return results[0]["result"] if len(results) == 1 else results