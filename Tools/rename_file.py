import os

from Common.debug_log import debug
def rename_file(path, new_name):
    debug(f"正在执行 rename_file 函数，path: {path},new_name: {new_name}")
    if not isinstance(new_name, str) or not new_name.strip():
        return "错误: new_name 不能为空。"

    # 兼容传入路径的情况，只取最后的文件名。
    normalized = new_name.strip().strip('"').strip("'").replace("\\", "/")
    file_name = normalized.split("/")[-1]
    if file_name in {"", ".", ".."}:
        return "错误: new_name 必须是有效文件名。"

    # 获取文件的目录和扩展名
    directory, old_name = os.path.split(path)
    _, old_extension = os.path.splitext(old_name)

    # new_name 自带扩展名时直接使用；否则沿用原文件扩展名。
    _, new_extension = os.path.splitext(file_name)
    final_name = file_name if new_extension else file_name + old_extension

    # 构建新的文件路径
    new_path = os.path.join(directory, final_name)

    # 重命名文件
    try:
        os.rename(path, new_path)
        return new_path
    except PermissionError:
        debug(f"错误: 无法重命名，文件 '{old_name}' 正被其他程序占用，请关闭该文件后再试。", "error")
        return f"错误: 无法重命名，文件 '{old_name}' 正被其他程序占用，请关闭该文件后再试。"
    except FileNotFoundError:
        debug(f"错误: 找不到文件 '{path}'，请检查路径是否正确。", "error")
        return f"错误: 找不到文件 '{path}'，请检查路径是否正确。"
    except Exception as e:
        debug(f"发生未知错误: {e}", "error")
        return f"发生未知错误: {e}"

    return None