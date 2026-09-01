import os


from Common.debug_log import debug
def create_file(path, content):
	debug(f"正在执行 create_file 函数，path: {path}")
	if not isinstance(path, str) or not path.strip():
		return "错误: path 不能为空。"

	if not isinstance(content, str):
		return "错误: content 必须是字符串。"

	normalized_path = os.path.normpath(path.strip().strip('"').strip("'"))
	parent_dir = os.path.dirname(normalized_path)

	if parent_dir:
		try:
			os.makedirs(parent_dir, exist_ok=True)
		except OSError as e:
			msg = f"Error in create: 创建目录 {parent_dir} 失败: {e}"
			debug(msg, "error")
			return msg

	try:
		with open(normalized_path, "w", encoding="utf-8") as f:
			f.write(content)
	except OSError as e:
		msg = f"Error in create: 写入 {normalized_path} 失败: {e}"
		debug(msg, "error")
		return msg

	return normalized_path