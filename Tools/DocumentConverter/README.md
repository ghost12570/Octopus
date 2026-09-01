# DocumentConverter

Octopus 的本地文档格式转换组件。转换结果写入文件，不把二进制内容塞入模型上下文。

## 支持范围

输入格式：

- PDF：`.pdf`
- Word：`.doc`、`.docx`
- Markdown：`.md`、`.markdown`
- PowerPoint：`.ppt`、`.pptx`

输出格式：

- PDF：`.pdf`
- Word：`.docx`
- Markdown：`.md`
- PowerPoint：`.pptx`

转换使用以下路线：

- Markdown、DOCX、PPTX 互转：Pandoc
- PDF 转其他格式：Docling 解析为 Markdown，再由 Pandoc 生成目标文件
- DOC、PPT 旧格式输入：LibreOffice 先转换为 DOCX、PPTX
- Word、PowerPoint 转 PDF：LibreOffice 直接导出
- Markdown 转 PDF：Pandoc 生成临时 DOCX，LibreOffice 再导出 PDF

Word、PDF、PowerPoint 的页面模型不同。跨类型转换会尽量保留标题、正文、列表、表格和图片，
但复杂排版、分页、动画、母版、公式或绘图对象可能重新排版。输出 Word/PPT 统一使用现代
`.docx`/`.pptx`，不生成旧式 `.doc`/`.ppt`。

## Windows 安装

安装 Pandoc：

```powershell
winget install --id JohnMacFarlane.Pandoc
```

安装 LibreOffice：

```powershell
winget install --id TheDocumentFoundation.LibreOffice
```

安装 PDF 输入所需的 Docling（Python 3.10+）：

```powershell
python -m pip install -r requirements.txt
```

重开终端后，`pandoc.exe` 和 `soffice.exe` 通常可被自动发现。也可以显式设置：

```powershell
$env:OCTOPUS_PANDOC_PATH = "C:\Program Files\Pandoc\pandoc.exe"
$env:OCTOPUS_SOFFICE_PATH = "C:\Program Files\LibreOffice\program\soffice.exe"
```

首次处理 PDF 时，Docling 可能需要下载模型，因此耗时会明显长于后续调用。

## 工具参数

- `input_path`：输入文件路径，必填
- `output_format`：`pdf`、`word/docx`、`markdown/md`、`ppt/pptx`，必填
- `output_path`：可选；不传时在源文件旁生成目标文件
- `overwrite`：是否覆盖已有输出，默认 `false`
- `timeout`：每个外部命令的超时秒数，默认 `300`

若源文件扩展名已经等于目标扩展名，默认输出名会追加 `_converted`，避免覆盖源文件。