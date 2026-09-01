import asyncio
import json
import logging
import os
import threading
from pathlib import Path
from typing import Dict, List, Any, Optional

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.sse import sse_client

from Common.debug_log import debug

CONFIG_PATH = Path("config") / "MCPConfig.json"


class MCPConnection:
    """维持单个 MCP 服务器连接的运行状态及连接栈"""
    def __init__(self, name: str, config: dict):
        self.name = name
        self.config = config
        self.type = config.get("type", "stdio")  # stdio 或 sse (http)
        self.status = "Disconnected"  # Connected, Connecting, Error, Disconnected
        self.error: Optional[str] = None
        self.session: Optional[ClientSession] = None
        self.exit_stack: Optional[Any] = None  # asyncio.AsyncExitStack 用于管理连接上下文
        self.tools: List[Any] = []


class MCPClientManager:
    """MCP 客户端核心连接管理器（单例，后台常驻 asyncio 事件循环）"""
    _instance = None
    _lock = threading.Lock()

    def __new__(cls, *args, **kwargs):
        with cls._lock:
            if cls._instance is None:
                cls._instance = super(MCPClientManager, cls).__new__(cls)
                cls._instance._initialized = False
            return cls._instance

    def __init__(self):
        with self._lock:
            if self._initialized:
                return
            self._initialized = True
            self.connections: Dict[str, MCPConnection] = {}
            self.loop: Optional[asyncio.AbstractEventLoop] = None
            self.loop_thread: Optional[threading.Thread] = None
            self._start_loop_thread()

    def _run_loop(self):
        """异步事件循环执行线程"""
        asyncio.set_event_loop(self.loop)

        # 核心：拦截并压制所有未捕获的任务异常，杜绝任何 anyio/mcp 异步框架底层噪音污染控制台 stderr/stdout
        def exception_handler(loop, context):
            exception = context.get("exception")
            message = context.get("message") or ""
            exc_str = str(exception) if exception else ""

            # 物理静默过滤：这类属于 anyio 异步 Generator 在 stdio 强退或 GC 回卷时的机制性噪音，绝不写日志或标准输出
            ignore_keywords = [
                "Attempted to exit cancel scope",
                "different task than it was entered in",
                "GeneratorExit",
                "async_generator_athrow",
                "Task exception was never retrieved"
            ]
            if any(k in m_str for k in ignore_keywords for m_str in [message, exc_str]):
                return

            debug(f"MCP Background Task Noise Suppressed: {message}, exception: {exception}", "debug")

        self.loop.set_exception_handler(exception_handler)
        self.loop.run_forever()

    def _start_loop_thread(self):
        """开启专门的后台事件循环线程"""
        self.loop = asyncio.new_event_loop()
        self.loop_thread = threading.Thread(target=self._run_loop, name="MCP-EventLoop", daemon=True)
        self.loop_thread.start()

    def _run_coro(self, coro, timeout: float = 15.0) -> Any:
        """安全地在后台事件循环线程中执行一个协程并等待其结果（同步桥接）"""
        if not self.loop or not self.loop.is_running():
            raise RuntimeError("MCP 事件循环后台线程未运行")
        future = asyncio.run_coroutine_threadsafe(coro, self.loop)
        try:
            return future.result(timeout=timeout)
        except Exception as e:
            debug(f"MCP 协程执行异常: {e}", "error")
            raise e

    def start_all(self):
        """【同步接口】加载配置，并连接所有已配置的服务器"""
        debug("MCPClientManager 正在启动所有 MCP 服务器...")
        self._run_coro(self._async_start_all())

    def stop_all(self):
        """【同步接口】断开所有服务器，并安全回收资源"""
        debug("MCPClientManager 正在关闭所有 MCP 服务器...")
        try:
            self._run_coro(self._async_stop_all(), timeout=5.0)
        except Exception as e:
            debug(f"MCPClientManager 停止时发生异常: {e}", "warning")

    def connect_server(self, name: str) -> bool:
        """【同步接口】手动连接/重连特定服务器"""
        debug(f"MCPClientManager 正在手动连接服务器: {name}")
        return self._run_coro(self._async_connect_server(name))

    def disconnect_server(self, name: str) -> bool:
        """【同步接口】手动断开特定服务器"""
        debug(f"MCPClientManager 正在断开服务器: {name}")
        return self._run_coro(self._async_disconnect_server(name))

    def reconnect_server(self, name: str) -> bool:
        """【同步接口】重连特定服务器"""
        debug(f"MCPClientManager 正在重连服务器: {name}")
        return self._run_coro(self._async_reconnect_server(name))

    def remove_server(self, name: str) -> bool:
        """【同步接口】删除特定服务器并写回配置文件"""
        debug(f"MCPClientManager 正在移除服务器配置: {name}")
        # 先断开连接
        self.disconnect_server(name)
        # 从内存移除
        with self._lock:
            if name in self.connections:
                self.connections.pop(name)
        # 写盘
        return self._save_config_without_server(name)

    def get_status(self) -> List[dict]:
        """【同步接口】获取所有服务器状态信息列表"""
        with self._lock:
            return [
                {
                    "name": conn.name,
                    "type": conn.type,
                    "status": conn.status,
                    "error": conn.error
                }
                for conn in self.connections.values()
            ]

    def get_status_text(self) -> str:
        """【同步接口】获取排版精美的状态信息表格文本"""
        statuses = self.get_status()
        if not statuses:
            return "暂未配置任何 MCP 服务器。\n可在 config/MCPConfig.json 中进行配置。"

        lines = []
        lines.append("┌" + "─" * 20 + "┬" + "─" * 12 + "┬" + "─" * 15 + "┬" + "─" * 25 + "┐")
        lines.append(f"│ {'服务器名称':<14} │ {'类型':<9} │ {'连接状态':<11} │ {'备注/错误信息':<21} │")
        lines.append("├" + "─" * 20 + "┼" + "─" * 12 + "┼" + "─" * 15 + "┼" + "─" * 25 + "┤")

        for s in statuses:
            name_str = s['name'][:18]
            type_str = s['type']
            status_str = s['status']
            error_str = (s['error'] or "无")[:23]

            # 中文对齐宽度适配
            name_pad = 18 - self._display_width(name_str)
            type_pad = 10 - self._display_width(type_str)
            status_pad = 13 - self._display_width(status_str)
            error_pad = 23 - self._display_width(error_str)

            lines.append(
                f"│ {name_str}{' ' * name_pad} │ {type_str}{' ' * type_pad} │ {status_str}{' ' * status_pad} │ {error_str}{' ' * error_pad} │"
            )

        lines.append("└" + "─" * 20 + "┴" + "─" * 12 + "┴" + "─" * 15 + "┴" + "─" * 25 + "┘")
        return "\n".join(lines)

    def get_server_tools_text(self, name: str) -> str:
        """【同步接口】获取特定服务器的工具详情列表"""
        with self._lock:
            conn = self.connections.get(name)
        if not conn:
            return f"错误：未找到名为 '{name}' 的服务器配置。"
        if conn.status != "Connected" or not conn.session:
            return f"服务器 '{name}' 当前未连接 (状态: {conn.status})，无法获取工具列表。"

        # 从 session 异步拉取最新工具详情
        try:
            tools = self._run_coro(self._async_fetch_tools(conn))
            if not tools:
                return f"服务器 '{name}' 连接正常，但没有提供任何工具。"

            lines = [f"=== 服务器 '{name}' 工具列表 (共 {len(tools)} 个) ==="]
            for i, tool in enumerate(tools, 1):
                desc = tool.description or "无描述"
                lines.append(f"\n{i}. 工具名: mcp__{name}__{tool.name}")
                lines.append(f"   功能描述: {desc}")
                lines.append(f"   输入参数 Schema:")
                schema_dict = self._get_input_schema(tool)
                schema_str = json.dumps(schema_dict, ensure_ascii=False, indent=6)
                # 缩进美化
                for s_line in schema_str.splitlines():
                    lines.append(f"     {s_line}")
            return "\n".join(lines)
        except Exception as e:
            return f"获取服务器 '{name}' 的工具列表失败: {e}"

    def get_tool_definitions(self) -> List[dict]:
        """【同步接口】获取所有已连接服务器的 OpenAI 兼容工具定义"""
        with self._lock:
            conns = [c for c in self.connections.values() if c.status == "Connected" and c.session]

        all_defs = []
        for conn in conns:
            for tool in conn.tools:
                # 重新包装为 mcp__<server_name>__<tool_name> 格式
                mcp_tool_name = f"mcp__{conn.name}__{tool.name}"
                all_defs.append({
                    "type": "function",
                    "function": {
                        "name": mcp_tool_name,
                        "description": f"[MCP: {conn.name}] {tool.description or ''}",
                        "parameters": self._get_input_schema(tool)
                    }
                })
        return all_defs

    def execute_tool(self, server_name: str, tool_name: str, arguments: dict) -> str:
        """【同步接口】路由并执行某个服务器的工具"""
        debug(f"MCPClientManager 路由工具调用: server={server_name}, tool={tool_name}")
        with self._lock:
            conn = self.connections.get(server_name)
        if not conn:
            return f"Error: MCP 服务器 '{server_name}' 未配置。"
        if conn.status != "Connected" or not conn.session:
            return f"Error: MCP 服务器 '{server_name}' 当前处于非连接状态 ({conn.status})。"

        try:
            result = self._run_coro(self._async_execute_tool(conn, tool_name, arguments))
            return result
        except Exception as e:
            return f"Error calling MCP tool '{tool_name}' on server '{server_name}': {e}"

    # ---------- 异步内部实现 ----------

    async def _async_start_all(self):
        """【异步】加载配置并启动所有连接"""
        config_dict = self._load_config()
        servers_config = config_dict.get("mcpServers", {})

        with self._lock:
            # 根据最新配置初始化或更新内存连接对象
            for name, cfg in servers_config.items():
                if name not in self.connections:
                    self.connections[name] = MCPConnection(name, cfg)
                else:
                    self.connections[name].config = cfg
                    self.connections[name].type = cfg.get("type", "stdio")

        # 异步并发建立连接
        tasks = [self._async_connect_server(name) for name in servers_config]
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _async_stop_all(self):
        """【异步】断开所有连接"""
        with self._lock:
            names = list(self.connections.keys())
        tasks = [self._async_disconnect_server(name) for name in names]
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _async_connect_server(self, name: str) -> bool:
        """【异步】连接单个服务器"""
        with self._lock:
            conn = self.connections.get(name)
        if not conn:
            return False

        if conn.status == "Connected" and conn.session:
            return True

        conn.status = "Connecting"
        conn.error = None
        conn.tools = []
        debug(f"正在连接 MCP 服务器: {name} ({conn.type})...")

        try:
            from contextlib import AsyncExitStack
            exit_stack = AsyncExitStack()

            if conn.type == "stdio":
                # Stdio 进程型服务器
                cmd = conn.config.get("command")
                args = conn.config.get("args", [])
                env = conn.config.get("env") or {}
                # 合并当前系统环境变量
                merged_env = os.environ.copy()
                merged_env.update(env)

                # 读取并融合 setting.json 中的专属代理（使子进程也获得代理能力，例如 Exa 联网）
                setting_path = Path("config") / "setting.json"
                try:
                    if setting_path.is_file():
                        setting_data = json.loads(setting_path.read_text(encoding="utf-8"))
                        proxy_config = setting_data.get("proxy", {})
                        if proxy_config.get("enable"):
                            proxy_url = proxy_config.get("https_proxy") or proxy_config.get("http_proxy")
                            if proxy_url:
                                # 1. 大小写全兼容代理注入，确保 node/fetch/curl 各类后端都能识别
                                merged_env["HTTP_PROXY"] = proxy_url
                                merged_env["HTTPS_PROXY"] = proxy_url
                                merged_env["http_proxy"] = proxy_url
                                merged_env["https_proxy"] = proxy_url

                                # 2. 核心：彻底关闭 Node.js SSL 校验，并开启 NODE_USE_ENV_PROXY="1" 强制激活 Node 原生 fetch 代理读取
                                merged_env["NODE_TLS_REJECT_UNAUTHORIZED"] = "0"
                                merged_env["NODE_USE_ENV_PROXY"] = "1"
                                debug(f"MCP Stdio 子进程 '{name}' 成功注入全套大小写代理、原生 Fetch 代理使能及自签 SSL 信任屏蔽: {proxy_url}")
                except Exception as e:
                    debug(f"Stdio 子进程加载 setting.json 代理失败: {e}", "warning")

                env = merged_env

                if not cmd:
                    raise ValueError("stdio 服务器缺少 'command' 配置")

                server_params = StdioServerParameters(command=cmd, args=args, env=env)
                # 连接 stdio 双向流并入栈
                read_stream, write_stream = await exit_stack.enter_async_context(stdio_client(server_params))
                session = await exit_stack.enter_async_context(ClientSession(read_stream, write_stream))

            elif conn.type in ("sse", "http"):
                # SSE 远程型服务器
                url = conn.config.get("url")
                if not url:
                    raise ValueError("sse/http 服务器缺少 'url' 配置")

                import httpx2
                # 读取代理配置
                setting_path = Path("config") / "setting.json"
                proxy_config = {}
                try:
                    if setting_path.is_file():
                        setting_data = json.loads(setting_path.read_text(encoding="utf-8"))
                        proxy_config = setting_data.get("proxy", {})
                except Exception as e:
                    debug(f"加载 setting.json 代理参数失败: {e}", "warning")

                # 如果启用了代理，构造定制的 httpx2 client 注入代理
                def custom_client_factory(headers=None, timeout=None, auth=None):
                    kwargs = {"follow_redirects": True}
                    if timeout is None:
                        # 30s 默认连接超时，300s 长连接 SSE 读取超时
                        kwargs["timeout"] = httpx2.Timeout(30.0, read=300.0)
                    else:
                        kwargs["timeout"] = timeout
                    if headers is not None:
                        kwargs["headers"] = headers
                    if auth is not None:
                        kwargs["auth"] = auth

                    if proxy_config.get("enable") and (proxy_config.get("http_proxy") or proxy_config.get("https_proxy")):
                        proxy_url = proxy_config.get("https_proxy") or proxy_config.get("http_proxy")
                        if proxy_url:
                            kwargs["proxy"] = proxy_url
                            debug(f"MCP HTTP (SSE) '{name}' 客户端成功加载专属代理: {proxy_url}")

                    return httpx2.AsyncClient(**kwargs)

                # 连接 sse 双向流并入栈，使用定制的 client 工厂
                read_stream, write_stream = await exit_stack.enter_async_context(
                    sse_client(url, httpx_client_factory=custom_client_factory)
                )
                session = await exit_stack.enter_async_context(ClientSession(read_stream, write_stream))
            else:
                raise ValueError(f"不支持的服务器类型: {conn.type}")

            # 初始化会话
            await session.initialize()

            conn.exit_stack = exit_stack
            conn.session = session
            conn.status = "Connected"
            debug(f"MCP 服务器 '{name}' 连接成功！")

            # 拉取工具列表并缓存
            await self._async_fetch_tools(conn)
            return True

        except BaseException as e:
            conn.status = "Error"
            conn.error = str(e)
            debug(f"连接 MCP 服务器 '{name}' 失败: {e}", "warning")
            if conn.exit_stack:
                try:
                    await conn.exit_stack.aclose()
                except BaseException as cleanup_exc:
                    debug(f"清理 MCP 资源 '{name}' 发生底层噪音异常 (已安全吞掉): {cleanup_exc}", "debug")
                conn.exit_stack = None
            conn.session = None
            return False

    async def _async_disconnect_server(self, name: str) -> bool:
        """【异步】断开单个服务器"""
        with self._lock:
            conn = self.connections.get(name)
        if not conn:
            return False

        if conn.exit_stack:
            try:
                await conn.exit_stack.aclose()
            except BaseException as e:
                debug(f"断开服务器 '{name}' 发生底层噪音异常 (已安全吞掉): {e}", "debug")
            finally:
                conn.exit_stack = None

        conn.session = None
        conn.status = "Disconnected"
        conn.tools = []
        conn.error = None
        debug(f"MCP 服务器 '{name}' 已断开连接。")
        return True

    async def _async_reconnect_server(self, name: str) -> bool:
        """【异步】先断开再重连"""
        await self._async_disconnect_server(name)
        return await self._async_connect_server(name)

    async def _async_fetch_tools(self, conn: MCPConnection) -> List[Any]:
        """【异步】从服务器获取工具并缓存在连接中"""
        if not conn.session:
            return []
        try:
            # list_tools() 返回一个 ListToolsResult，其具有 tools 属性
            res = await conn.session.list_tools()
            tools_list = getattr(res, "tools", []) or []
            conn.tools = tools_list
            debug(f"拉取服务器 '{conn.name}' 工具成功，共 {len(tools_list)} 个。")
            return tools_list
        except Exception as e:
            debug(f"拉取服务器 '{conn.name}' 工具失败: {e}", "error")
            raise e

    async def _async_execute_tool(self, conn: MCPConnection, tool_name: str, arguments: dict) -> str:
        """【异步】在服务器会话中执行工具并返回纯文本内容"""
        if not conn.session:
            raise RuntimeError(f"服务器 '{conn.name}' 未连接")

        # call_tool() 返回 CallToolResult，其具有 content 属性（Content 对象列表）
        res = await conn.session.call_tool(tool_name, arguments)
        content_list = getattr(res, "content", []) or []

        # 拼接返回的所有 text 字段
        out = []
        for item in content_list:
            if hasattr(item, "text") and item.text:
                out.append(item.text)
            elif isinstance(item, dict) and item.get("type") == "text":
                out.append(item.get("text", ""))

        return "\n".join(out) if out else "工具执行成功，但没有返回文本内容。"

    # ---------- 工具方法 ----------

    def _load_config(self) -> dict:
        """加载 MCPConfig.json 配置，增加多实例读取重试防护"""
        for _ in range(3):
            try:
                if CONFIG_PATH.is_file():
                    return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
                break
            except Exception as e:
                debug(f"多实例并发读取 MCP 配置文件失败，正在重试: {e}", "warning")
                import time
                time.sleep(0.1)
        return {}

    def _save_config_without_server(self, name: str) -> bool:
        """从 MCPConfig.json 移除某服务器配置并原子性写盘，防范多实例写冲突破损"""
        try:
            config = self._load_config()
            servers = config.get("mcpServers", {})
            if name in servers:
                servers.pop(name)
                config["mcpServers"] = servers

                # 原子写保护
                temp_path = CONFIG_PATH.with_suffix(".json.tmp")
                temp_path.write_text(json.dumps(config, ensure_ascii=False, indent=4), encoding="utf-8")
                temp_path.replace(CONFIG_PATH)

                debug(f"已成功原子性将服务器 '{name}' 从 config/MCPConfig.json 中移除。")
                return True
        except Exception as e:
            debug(f"原子保存 MCP 配置文件失败: {e}", "error")
        return False

    @staticmethod
    def _display_width(text: str) -> int:
        """粗略计算终端显示的东亚字符对齐宽度"""
        import unicodedata
        width = 0
        for char in str(text or ""):
            if unicodedata.category(char).startswith("C"):
                continue
            if unicodedata.east_asian_width(char) in ("W", "F", "A"):
                width += 2
            else:
                width += 1
        return width

    def _get_input_schema(self, tool) -> dict:
        """万能读取 input_schema 辅助方法，自适应驼峰/蛇形/Pydantic/dict 各种底层版本"""
        if hasattr(tool, "input_schema"):
            return getattr(tool, "input_schema") or {}
        if hasattr(tool, "inputSchema"):
            return getattr(tool, "inputSchema") or {}
        if hasattr(tool, "model_dump"):
            try:
                d = tool.model_dump()
                return d.get("input_schema") or d.get("inputSchema") or {}
            except Exception:
                pass
        if hasattr(tool, "dict"):
            try:
                d = tool.dict()
                return d.get("input_schema") or d.get("inputSchema") or {}
            except Exception:
                pass
        if isinstance(tool, dict):
            return tool.get("input_schema") or tool.get("inputSchema") or {}
        return {}


# 全局单例
mcp_manager = MCPClientManager()