from Common.debug_log import debug
def edit_file(path, mode, new_str, old_str=None, anchor_str=None):
	
	if not isinstance(path, str) or not path.strip():
		return "错误: path 不能为空。"

	if mode not in {"replace", "insert"}:
		return "错误: mode 仅支持 replace 或 insert。"

	if not isinstance(new_str, str):
		return "错误: new_str 必须是字符串。"

	try:
		with open(path, "r", encoding="utf-8") as f:
			content = f.read()
	except FileNotFoundError:
		msg = f"Error in edit: {path} 文件不存在"
		debug(msg, "error")
		return msg
	except UnicodeDecodeError:
		msg = f"Error in edit: {path} 编码不是 UTF-8"
		debug(msg, "error")
		return msg
	except OSError as e:
		msg = f"Error in edit: 读取 {path} 失败: {e}"
		debug(msg, "error")
		return msg

	if mode == "replace":
		if not isinstance(old_str, str) or old_str == "":
			return "错误: replace 模式下 old_str 为必填且必须是非空字符串。"

		count = content.count(old_str)
		if count == 0:
			return "错误: old_str 未在文件中找到，无法替换。"
		if count > 1:
			return "错误: old_str 在文件中出现多次，不满足唯一匹配要求。"

		updated = content.replace(old_str, new_str, 1)

	else:  # insert
		if not isinstance(anchor_str, str) or anchor_str == "":
			return "错误: insert 模式下 anchor_str 为必填且必须是非空字符串。"

		count = content.count(anchor_str)
		if count == 0:
			return "错误: anchor_str 未在文件中找到，无法插入。"
		if count > 1:
			return "错误: anchor_str 在文件中出现多次，无法确定插入位置。"

		insert_at = content.find(anchor_str) + len(anchor_str)
		updated = content[:insert_at] + new_str + content[insert_at:]

	try:
		with open(path, "w", encoding="utf-8") as f:
			f.write(updated)
	except OSError as e:
		msg = f"Error in edit: 写入 {path} 失败: {e}"
		debug(msg, "error")
		return msg

	return path