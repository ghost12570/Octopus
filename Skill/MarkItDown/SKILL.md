---
name: MarkItDown
description: 将PDF、Word、Excel、PPT、HTML等文档转换为Markdown文本，基于微软MarkItDown工具。支持PDF页码裁剪范围转换。触发词：文档转markdown、pdf转md、word转md、markitdown、convert doc。
---

# MarkItDown 技能 🛠️📄

本技能集成了微软官方开源的 **MarkItDown** 工具，支持将多种常见文档格式（如 PDF、Word、Excel、PPT、HTML、图片、音频等）完美转换为结构化的 Markdown 文本，极大地方便了后期的文本处理或作为大模型/RAG的输入。

**🎉 新增特性**：现已支持 PDF 文件的**页码范围限制**！能够自动进行裁剪并转换指定范围的页面，有效节省资源和处理时间。

## 可用脚本
- `Skill/MarkItDown/markitdown_convert.py` —— 核心转换脚本，提供 Python API 和命令行调用方式。
  - **函数接口**：`ConvertFileToMarkdown(inputFilePath: str, outputFilePath: str = None, startPage: int = None, endPage: int = None) -> str`
  - **命令行调用**：
    - **全部转换**：`python Skill/MarkItDown/markitdown_convert.py <输入文件路径> [输出文件路径]`
    - **限定页码范围**：`python Skill/MarkItDown/markitdown_convert.py <输入文件路径> [输出文件路径] --start <开始页码> --end <结束页码>` (页码从 1 开始计算，闭区间)

## 支持转换的格式
- **PDF**: (.pdf) 提取文字与布局（支持通过 `--start` / `--end` 限定页码范围，依赖 `pypdf`）
- **Office Word**: (.docx) 转换文本、段落与格式
- **Office Excel**: (.xlsx) 转换为 Markdown 纯文本表格
- **Office PowerPoint**: (.pptx) 转换演示文稿幻灯片
- **HTML**: (.html/.htm) 提取正文并转换为 Markdown
- **图片与音频**: 支持提取元数据或结合LLM多模态识别

## 使用流程 🚀
1. **定位输入文件**：确认要转换的源文件存在（支持相对路径或绝对路径）。
2. **运行转换**（以限定第 1 页到第 3 页为例）：
   - **通过命令行**：
     ```bash
     python C:\Users\HYG2SZH\Desktop\My\MyTool\Octopus\Skill\MarkItDown\markitdown_convert.py C:\path\to\document.pdf --start 1 --end 3
     ```
   - **通过 Python 代码调用**：
     ```python
     from Skill.MarkItDown.markitdown_convert import ConvertFileToMarkdown
     ConvertFileToMarkdown("C:/path/to/document.pdf", startPage=1, endPage=3)
     ```
3. **获取输出**：默认会在源文件同目录下生成同名的 `.md` 文件（如 `document.md`），转换成功后会返回转换后的 Markdown 绝对路径。
4. **结果应用**：读取生成的 Markdown 文件并返回给用户，或者作为大模型上下文背景。

## 注意事项 ⚠️
- 输入文件必须真实存在。
- 页码裁剪逻辑仅适用于 PDF 文件，非 PDF 文件指定页码参数时将给出警告并默认转换整个文件。
- PDF 裁剪依赖 `pypdf` 库，请确保运行环境中已安装。
- 在内网环境安装和运行时，若缺少依赖，请确保使用正确的 Bosch 代理参数。
- 转换复杂的包含扫描图的 PDF 时，可能需要额外 OCR 工具的配合。