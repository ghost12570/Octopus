from Common.debug_log import debug
def multi_edit_file(path, edits):
	"""
	对同一个文件批量执行多处编辑（replace 或 insert），原子性写入：
	只有所有 edits 全部校验通过并应用成功，才会把结果写回磁盘；任一条
	edit 失败都会立即中止，原文件保持不变，并返回错误信息。

	参数:
		path  (str): 目标文件路径，必须已存在且为 UTF-8 文本文件。
		edits (list): 编辑项列表，按顺序依次应用。每个元素是 dict，字段:
			- mode      (str): "replace" 或 "insert"，必填。
			- new_str   (str): 新内容，必填。
			- old_str   (str): replace 模式必填，需在文件中唯一匹配。
			- anchor_str(str): insert 模式必填，需在文件中唯一匹配，新内容插到其后。

	返回:
		成功返回 path 字符串；失败返回 "错误: ..." 字符串。
	"""

	# ---- 基本参数校验 ----
	if not isinstance(path, str) or not path.strip():
		return "错误: path 不能为空。"

	if not isinstance(edits, list) or len(edits) == 0:
		return "错误: edits 必须是非空列表。"

	# ---- 读取原文件内容 ----
	try:
		with open(path, "r", encoding="utf-8") as f:
			content = f.read()
	except FileNotFoundError:
		msg = f"Error in multi_edit: {path} 文件不存在"
		debug(msg, "error")
		return msg
	except UnicodeDecodeError:
		msg = f"Error in multi_edit: {path} 编码不是 UTF-8"
		debug(msg, "error")
		return msg
	except OSError as e:
		msg = f"Error in multi_edit: 读取 {path} 失败: {e}"
		debug(msg, "error")
		return msg

	# ---- 逐条应用编辑（在内存中进行，全部成功才落盘）----
	working = content  # 工作副本，逐条 edit 更新它
	for idx, edit in enumerate(edits):
		# 每条 edit 的字段校验
		if not isinstance(edit, dict):
			return f"错误: edits[{idx}] 必须是字典。"

		mode = edit.get("mode")
		new_str = edit.get("new_str")
		old_str = edit.get("old_str")
		anchor_str = edit.get("anchor_str")

		if mode not in {"replace", "insert"}:
			return f"错误: edits[{idx}] 的 mode 必须是 replace 或 insert。"
		if not isinstance(new_str, str):
			return f"错误: edits[{idx}] 缺少 new_str 或 new_str 不是字符串。"

		if mode == "replace":
			# replace 模式：old_str 必须非空、唯一匹配
			if not isinstance(old_str, str) or old_str == "":
				return f"错误: edits[{idx}] replace 模式下 old_str 为必填且必须是非空字符串。"

			count = working.count(old_str)
			if count == 0:
				return f"错误: edits[{idx}] old_str 未在文件中找到，无法替换。"
			if count > 1:
				return f"错误: edits[{idx}] old_str 在文件中出现多次，不满足唯一匹配要求。"

			working = working.replace(old_str, new_str, 1)  # 只替换第一处（已校验唯一）

		else:  # insert
			# insert 模式：anchor_str 必须非空、唯一匹配，new_str 插到其后面
			if not isinstance(anchor_str, str) or anchor_str == "":
				return f"错误: edits[{idx}] insert 模式下 anchor_str 为必填且必须是非空字符串。"

			count = working.count(anchor_str)
			if count == 0:
				return f"错误: edits[{idx}] anchor_str 未在文件中找到，无法插入。"
			if count > 1:
				return f"错误: edits[{idx}] anchor_str 在文件中出现多次，无法确定插入位置。"

			insert_at = working.find(anchor_str) + len(anchor_str)  # 锚点末尾位置
			working = working[:insert_at] + new_str + working[insert_at:]

	# ---- 全部 edit 成功，原子性写回磁盘 ----
	try:
		with open(path, "w", encoding="utf-8") as f:
			f.write(working)
	except OSError as e:
		msg = f"Error in multi_edit: 写入 {path} 失败: {e}"
		debug(msg, "error")
		return msg

	return path