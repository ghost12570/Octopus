---
name: TokenCalculator
description: 计算本地文本文档的Token数量，基于tiktoken(cl100k_base/GPT-4)，方便评估大模型上下文消耗。触发词：计算token、token数量、token计算、token count。
---

# Token Calculator 技能 🧮

本技能帮助用户计算本地文本文档的大致 Token 数量，方便用户在发起长文本输入或做大模型上下文管理前评估 Token 消耗。

## 技能说明

当用户要求计算某个文件或某段文本的 Token 数时，你可以使用本技能提供的脚本来计算。脚本使用 `tiktoken` 库来计算基于 `cl100k_base` (GPT-4 系列) 的 Token 数。

## 脚本位置与使用方法

- **脚本路径**：`Skill/TokenCalculator/token_calculator.py`
- **执行环境**：需要本地 Python 环境。
- **调用方式**：通过 `run_bash_command` 或 `python_exec` 运行该脚本。

### 命令行示例

```bash
python Skill/TokenCalculator/token_calculator.py <file_path> [--encoding cl100k_base]
```

## 执行流程
1. 确认用户提供的目标文件路径是否有效，如果用户提供的是一段文本，可以先将其临时保存到一个文件中。
2. 调用工具执行 `python Skill/TokenCalculator/token_calculator.py <file_path>`。
3. 读取执行结果，提取并向用户报告文件包含的字符数和计算得出的 Token 数量。
4. 如果脚本提示缺少 `tiktoken` 库，建议提醒用户这只是估算值，或者帮助用户安装该依赖 `pip install tiktoken`。

> 💡 **Tip**: 对于超大文件，不要使用 `read_file` 直接读取文件全部内容，而是直接传递路径给该脚本，以节省你自己的 Token。