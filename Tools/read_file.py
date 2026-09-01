import os
from pathlib import Path

from Common.debug_log import debug
def read_file(filepath,line_range :tuple=None):
    """读取文本文件，可按行范围切片返回内容。"""
    # 参数存在性校验
    if not filepath:
        msg = "Error in read: filepath 不能为空"
        debug(msg, "error")
        return msg
    # 参数类型校验
    elif not isinstance(filepath, str):
        msg = "Error in read: filepath 必须是字符串"
        debug(msg, "error")
        return msg
    # line_range 需要是 (start, end) 形式
    elif line_range is not None and (not isinstance(line_range, tuple) or len(line_range) != 2):
        msg = "Error in read: line_range 必须是包含两个整数的元组"
        debug(msg, "error")
        return msg
    # 目录不能按文件读取
    elif Path(filepath).is_dir():
        msg = f"Error in read: {filepath} 是一个目录，无法读取"
        debug(msg, "error")
        return msg
    else :
        try:
            with open(filepath, "r", encoding="utf-8") as f:
                if line_range:
                    # 调用方按“自然行号”传参（1-based 且结束行包含），
                    # 这里转换为 Python 切片（0-based 且结束下标不包含）。
                    start, end = line_range
                    lines = f.readlines()
                    start_index = max(0, start - 1)
                    end_index = max(start_index, end)
                    return "".join(lines[start_index:end_index]).strip()
                else:
                    # 未指定行范围则返回全文
                    return f.read().strip()
        # 常见文件读取异常统一转为可读错误信息
        except FileNotFoundError:
            msg = f"Error in read: {filepath} 文件不存在"
            debug(msg, "error")
            return msg
        except UnicodeDecodeError:
            msg = f"Error in read: {filepath} 编码不是 UTF-8"
            debug(msg, "error")
            return msg
        except OSError as e:
            msg = f"Error in read: 读取 {filepath} 失败: {e}"
            debug(msg, "error")
            return msg