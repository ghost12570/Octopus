import json

from Common.debug_log import debug


def _load_file(path: str, as_json: bool = False):
    """读取文本或 JSON 文件，统一返回错误字符串。"""
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f) if as_json else f.read().strip()
    except FileNotFoundError:
        msg = f"Error in SessionControl: {path} 文件不存在"
        debug(msg, "error")
        return msg
    except UnicodeDecodeError:
        msg = f"Error in SessionControl: {path} 编码不是 UTF-8"
        debug(msg, "error")
        return msg
    except json.JSONDecodeError as e:
        msg = f"Error in SessionControl: {path} 不是合法 JSON: {e}"
        debug(msg, "error")
        return msg
    except OSError as e:
        msg = f"Error in SessionControl: 读取 {path} 失败: {e}"
        debug(msg, "error")
        return msg








def Get_Toolslist()->list:
    tools_config = _load_file("./Tools/Tools.json", as_json=True)
    local_definitions = []
    if isinstance(tools_config, dict):
        local_definitions = tools_config.get("TOOLS") or []
    else:
        debug("Error in Get_Toolslist: Tools.json 不是合法 JSON", "error")
        local_definitions = []

    try:
        from MCP.MCPClientManager import mcp_manager
        mcp_definitions = mcp_manager.get_tool_definitions()
        if mcp_definitions:
            debug(f"成功加载并合并 {len(mcp_definitions)} 个 MCP 工具")
            return local_definitions + mcp_definitions
    except Exception as e:
        debug(f"合并 MCP 工具列表失败: {e}", "warning")

    return local_definitions