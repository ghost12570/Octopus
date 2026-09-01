"""
结构化提问工具

让模型在遇到"必须由用户决策"的岔路时，向用户提出结构化问题（带选项），
而不是停在原地空想或擅自猜测。
设计要点：
1. 通过标准输入交互，与项目现有 input() 风格一致
2. 支持单选（默认）和多选，模型可按需指定
3. 选项之外允许用户输入自定义答案（"Other"），避免把用户锁死在预设选项里
4. 校验失败时返回错误字符串，不抛异常
"""

import json

# 一次提问最多允许的选项数（Claude Code 的上限是 4，这里保持一致）
AskMaxOptions = 4
# 一次最多允许提出的问题数
AskMaxQuestions = 4


def _ask_one_question(question_idx: int, question: dict) -> dict:
    """
    就单个问题与用户交互，返回该问题的答案 dict。
    返回结构：{"question": str, "answer": str, "header": str}
    """
    header = (question.get("header") or "").strip()
    q_text = (question.get("question") or "").strip()
    options = question.get("options", [])
    multi = bool(question.get("multiSelect", False))

    # 打印问题标题与内容
    print("\n" + "=" * 60)
    print(f"[问题 {question_idx}] {header}")
    print(q_text)

    # 渲染选项
    valid_options: list[dict] = []  # {"label": str, "description": str}
    if isinstance(options, list):
        for opt in options:
            if isinstance(opt, dict):
                label = (opt.get("label") or "").strip()
                if not label:
                    continue
                desc = (opt.get("description") or "").strip()
                valid_options.append({"label": label, "description": desc})

    # 没有合法选项时退化为自由输入
    if not valid_options:
        raw = input("请输入你的回答: ").strip()
        return {"question": q_text, "header": header, "answer": raw or "(空)"}

    # 打印选项列表
    print("选项：")
    for i, opt in enumerate(valid_options, start=1):
        suffix = f" —— {opt['description']}" if opt["description"] else ""
        print(f"  {i}. {opt['label']}{suffix}")
    print(f"  0. 其他（手动输入）")

    # 构造提示语
    if multi:
        hint = "可多选，用逗号或空格分隔多个序号"
    else:
        hint = "请输入序号"
    prompt_text = f"{hint}（1-{len(valid_options)}，0=自定义）："

    # ---- 循环读取直到拿到合法输入 ----
    while True:
        raw = input(prompt_text).strip()
        if not raw:
            print("输入不能为空，请重试。")
            continue

        # 自定义输入
        if raw == "0":
            custom = input("请输入你的自定义回答: ").strip()
            return {"question": q_text, "header": header, "answer": custom or "(空)"}

        # 解析序号（支持 "1" / "1,3" / "1 3"）
        parts = [p for p in raw.replace(",", " ").split() if p]
        try:
            indices = [int(p) for p in parts]
        except ValueError:
            print("输入包含非数字，请重试。")
            continue

        # 校验序号范围
        if any(i < 1 or i > len(valid_options) for i in indices):
            print(f"序号需在 1-{len(valid_options)} 之间，请重试。")
            continue

        # 多选校验：非 multiSelect 模式只允许一个序号
        if not multi and len(indices) > 1:
            print("该问题为单选，只能输入一个序号，请重试。")
            continue

        # 取出对应标签
        chosen_labels = [valid_options[i - 1]["label"] for i in indices]
        answer = " | ".join(chosen_labels) if multi else chosen_labels[0]
        return {"question": q_text, "header": header, "answer": answer}


def ask_user_question(questions: list[dict]) -> str:
    """
    向用户提出一个或多个结构化问题，并等待用户作答。

    参数:
        questions: 问题列表，每个元素是 dict，字段：
            - question   (str): 完整问题描述，必填
            - header     (str): 简短标签（≤12 字符），可选
            - multiSelect(bool): 是否允许多选，默认 False
            - options    (list): 选项列表，每项是 {"label": str, "description": str}

    返回:
        JSON 字符串，形如：
        {"ok": true, "answers": [{"question":..., "header":..., "answer":...}, ...]}
        校验失败返回 {"ok": false, "error": "..."}
    """
    # ---- 基本校验 ----
    if not isinstance(questions, list) or len(questions) == 0:
        return json.dumps({"ok": False, "error": "questions 必须是非空列表"}, ensure_ascii=False)
    if len(questions) > AskMaxQuestions:
        return json.dumps(
            {"ok": False, "error": f"问题数 {len(questions)} 超过上限 {AskMaxQuestions}"},
            ensure_ascii=False,
        )

    # 逐个校验问题结构
    cleaned: list[dict] = []
    for idx, q in enumerate(questions):
        if not isinstance(q, dict):
            return json.dumps(
                {"ok": False, "error": f"questions[{idx}] 必须是字典"}, ensure_ascii=False
            )
        q_text = (q.get("question") or "").strip()
        if not q_text:
            return json.dumps(
                {"ok": False, "error": f"questions[{idx}] 缺少 question 或 question 为空"},
                ensure_ascii=False,
            )
        options = q.get("options", [])
        if isinstance(options, list) and len(options) > AskMaxOptions:
            return json.dumps(
                {"ok": False, "error": f"questions[{idx}] 选项数 {len(options)} 超过上限 {AskMaxOptions}"},
                ensure_ascii=False,
            )
        cleaned.append(q)

    # ---- 逐个提问 ----
    print("\n" + "#" * 60)
    print("# 模型需要你做以下决策，请回答：")
    print("#" * 60)

    answers = []
    for i, q in enumerate(cleaned, start=1):
        ans = _ask_one_question(i, q)
        answers.append(ans)

    return json.dumps({"ok": True, "answers": answers}, ensure_ascii=False)