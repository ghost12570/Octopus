"""Agent 进程入口与 UI 消息路由。"""

import threading

from SessionManage.SessionControl import (
    CreateNewSession,
    DeleteSession,
    DeleteSessions,
    GetSessionList,
    ReplaceSystemPrompt,
    StartSession,
    _ExitSession,
    get_current_role,
)
from Skill.SkillsManager.SkillScan import InitSkillManager
from UACom import AG_UI_protocol as aup
from Common.debug_log import debug


def Agent_Task_Background(Pipe_conn):
    # 启动时扫描 Skill/ 检测增删改，加载技能内存缓存（后续新会话注入系统提示词用）。
    try:
        InitSkillManager()
    except Exception as exc:
        debug(f"技能管理器初始化失败（不影响主流程）: {exc}", "warning")

    # 启动时初始化并自动连接所有已配置的 MCP 服务器
    try:
        from MCP.MCPClientManager import mcp_manager
        mcp_manager.start_all()
    except Exception as exc:
        debug(f"MCP 客户端管理器连接失败（不影响主流程）: {exc}", "error")

    debug(f"Agent 进程已启动，进程ID: {threading.get_ident()}")
    try:
        while True:
            try:
                if not Pipe_conn.poll(0.1):
                    continue
                msg = Pipe_conn.recv()
            except KeyboardInterrupt:
                # Windows 控制台 Ctrl+C 会广播到所有子进程；空闲时忽略。
                debug("Agent 空闲时忽略控制台中断", "warning")
                continue
            debug(
                f"收到消息: type={getattr(msg, 'type', None)}, "
                f"message={getattr(msg, 'message', '')}"
            )
            if msg.type == "U2A_CREATE_NEW_SESSION":
                result, session_id = CreateNewSession()
                if session_id:
                    Pipe_conn.send(
                        aup.ResponseMessage(
                            Status="success",
                            message=result,
                            eventid=msg.eventid,
                        )
                    )
                else:
                    Pipe_conn.send(
                        aup.ResponseMessage(
                            Status="error",
                            message="创建新会话失败",
                            eventid=msg.eventid,
                        )
                    )
            elif msg.type == "U2A_SELECT_SESSION":
                session_id = str(getattr(msg, "session_id", "") or "").strip()
                if session_id.isdigit():
                    session_list, status, _ = GetSessionList()
                    index = int(session_id) - 1
                    if status == "success" and 0 <= index < len(session_list):
                        session_id = str(session_list[index].get("session_id") or "")
                debug(f"选择会话: {session_id}")
                if not session_id:
                    Pipe_conn.send(
                        aup.ResponseMessage(
                            Status="error",
                            message="无效的会话 ID",
                            eventid=msg.eventid,
                        )
                    )
                    continue
                StartSession(session_id, Pipe_conn)
                Pipe_conn.send(
                    aup.ResponseMessage("success", eventid=msg.eventid)
                )
            elif msg.type == "U2A_DELETE_SESSION":
                result, status = DeleteSession(msg.session_id)
                Pipe_conn.send(
                    aup.ResponseMessage(
                        Status="success" if status else "error",
                        message=(
                            result
                            or (
                                ""
                                if status
                                else f"删除会话: {msg.session_id} 失败"
                            )
                        ),
                        eventid=msg.eventid,
                    )
                )
            elif msg.type == "U2A_CANCEL_TIMER":
                # 处理 UI 空闲时发送的 U2A_CANCEL_TIMER 定时器强行终止消息
                timer_id = getattr(msg, "timer_id", "")
                if timer_id:
                    from Tools.create_timer import timer_manager
                    ok = timer_manager.cancel_timer(timer_id)
                    Pipe_conn.send(
                        aup.ResponseMessage(
                            Status="success" if ok else "error",
                            message=f"定时器 {timer_id[:8]}... 取消成功。" if ok else f"未找到定时器 {timer_id[:8]}... 或已过期。",
                            eventid=msg.eventid,
                        )
                    )
                else:
                    Pipe_conn.send(
                        aup.ResponseMessage(
                            Status="error",
                            message="未指定 timer_id 无法取消。",
                            eventid=msg.eventid,
                        )
                    )
                continue

            elif msg.type == "U2A_DELETE_SESSIONS":
                # 批量删除：多选删除场景，DeleteSessions 返回汇总消息与成功数。
                result, ok = DeleteSessions(getattr(msg, "session_ids", None) or [])
                Pipe_conn.send(
                    aup.ResponseMessage(
                        Status="success" if ok else "error",
                        message=result,
                        eventid=msg.eventid,
                    )
                )
            elif msg.type == "U2A_GET_SESSION_LIST":
                session_list, status, message = GetSessionList()
                Pipe_conn.send(
                    aup.SessionListResponse(
                        sessions=session_list,
                        status=status,
                        message=message,
                        eventid=msg.eventid,
                    )
                )
            elif msg.type in {
                "U2A_CLEAR_SESSION",
                "U2A_COMPACT_SESSION",
                "U2A_UNDO_FILES",
            }:
                # 空闲态没有活动会话；真正的清空/压缩/回退在 StartSession 内处理。
                Pipe_conn.send(
                    aup.ResponseMessage(
                        Status="error",
                        message="当前没有活动会话，请先发送消息或选择历史会话",
                        eventid=msg.eventid,
                    )
                )
            elif msg.type == "U2A_USER_COMMAND":
                command = str(getattr(msg, "command", "") or "").strip().lower()
                if command == "/role":
                    # 无活动会话时也允许 /role：只记下当前角色，
                    # 等下一条消息创建会话时自动沿用该提示词。
                    role_args = str(getattr(msg, "args", "") or "").strip() or None
                    message, ok = ReplaceSystemPrompt(None, role_args)
                    Pipe_conn.send(
                        aup.ResponseMessage(
                            Status="success" if ok else "error",
                            message=message,
                            eventid=msg.eventid,
                            # 回传当前 role，供 UI 底部状态栏立即刷新显示。
                            metadata={"role": get_current_role()},
                        )
                    )
                elif command == "/mcp":
                    from MCP.MCPClientManager import mcp_manager
                    mcp_args = str(getattr(msg, "args", "") or "").strip()
                    parts = mcp_args.split(None, 1)
                    sub_cmd = parts[0].lower() if parts else ""
                    target = parts[1] if len(parts) > 1 else ""

                    if not sub_cmd:
                        servers = mcp_manager.get_status()
                        Pipe_conn.send(aup.McpStatusResponse(servers=servers, eventid=msg.eventid))
                    elif sub_cmd == "tools" and target:
                        tools_text = mcp_manager.get_server_tools_text(target)
                        Pipe_conn.send(aup.McpToolsResponse(server_name=target, tools_text=tools_text, eventid=msg.eventid))
                    elif sub_cmd == "disconnect" and target:
                        ok = mcp_manager.disconnect_server(target)
                        msg_text = f"成功断开 MCP 服务器 '{target}' 的连接。" if ok else f"断开 MCP 服务器 '{target}' 失败。"
                        Pipe_conn.send(aup.ResponseMessage(Status="success" if ok else "error", message=msg_text, eventid=msg.eventid))
                    elif sub_cmd == "reconnect" and target:
                        ok = mcp_manager.reconnect_server(target)
                        msg_text = f"成功重连 MCP 服务器 '{target}'。" if ok else f"重连 MCP 服务器 '{target}' 失败。"
                        Pipe_conn.send(aup.ResponseMessage(Status="success" if ok else "error", message=msg_text, eventid=msg.eventid))
                    elif sub_cmd == "remove" and target:
                        ok = mcp_manager.remove_server(target)
                        msg_text = f"成功从配置中删除 MCP 服务器 '{target}'。" if ok else f"删除 MCP 服务器 '{target}' 失败。"
                        Pipe_conn.send(aup.ResponseMessage(Status="success" if ok else "error", message=msg_text, eventid=msg.eventid))
                    else:
                        Pipe_conn.send(aup.ResponseMessage(Status="error", message=f"未知的 /mcp 参数: {mcp_args}", eventid=msg.eventid))
                elif command in {"/clear", "/compact", "/undo"}:
                    Pipe_conn.send(
                        aup.ResponseMessage(
                            Status="error",
                            message="当前没有活动会话，请先发送消息或选择历史会话",
                            eventid=msg.eventid,
                        )
                    )
                else:
                    Pipe_conn.send(
                        aup.ResponseMessage(
                            Status="error",
                            message=f"未知命令或当前无法处理: {command}",
                            eventid=msg.eventid,
                        )
                    )
            elif msg.type == "U2A_USER_MESSAGE":
                _, session_id = CreateNewSession()
                debug(f"创建新会话: {session_id}")
                if not session_id:
                    Pipe_conn.send(
                        aup.ResponseMessage(
                            Status="error",
                            message="创建会话失败，无法处理消息",
                            eventid=getattr(msg, "eventid", None),
                        )
                    )
                    continue
                images = [
                    str(path)
                    for path in (getattr(msg, "images", None) or [])
                    if path
                ]
                initial_prompt = (
                    {"text": msg.message or "", "images": images}
                    if images
                    else msg.message
                )
                StartSession(
                    session_id,
                    Pipe_conn,
                    initial_prompt=initial_prompt,
                )
            elif msg.type == "U2A_EXIT":
                return
    except _ExitSession:
        return
    except KeyboardInterrupt:
        debug("Agent 进程收到中断，准备退出", "warning")
        return
    finally:
        try:
            from MCP.MCPClientManager import mcp_manager
            debug("Agent 进程正在退出，正在优雅回收所有 MCP 进程和连接...")
            mcp_manager.stop_all()
        except Exception as exc:
            debug(f"回收 MCP 资源异常: {exc}", "warning")
