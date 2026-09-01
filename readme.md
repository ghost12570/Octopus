# Octopus

## 安装

**一键安装（推荐）**：双击项目根目录的 `install.bat`。
脚本会自动创建 `.venv` 虚拟环境、安装全部 Python 依赖、下载 Chromium 内核，并检测 Pandoc/LibreOffice 等系统依赖。

**手动安装**：

```powershell
python -m venv .venv
.venv\Scripts\activate
python -m pip install -r requirements.txt
python -m playwright install chromium   # 仅 browser_action 工具需要
```

所有 Python 依赖集中在根目录 [requirements.txt](requirements.txt)，按工具分组并标注用途。
工具代码均为惰性导入：未装的库只在调用对应工具时报错，不影响 Octopus 启动与其它工具。
装不上的库可整行注释后跳过。

**系统依赖**（非 pip，仅特定工具需要）：

| 依赖 | 用途 | 安装 |
|------|------|------|
| Pandoc | DocumentConverter 转 Word/PPT | `winget install --id JohnMacFarlane.Pandoc` |
| LibreOffice | DocumentConverter 转 PDF/旧格式 | `winget install --id TheDocumentFoundation.LibreOffice` |
| Tesseract | ocr_image 文字识别（可选） | 官网下载，未装时自动用 rapidocr 后端 |

## 运行

```powershell
.venv\Scripts\activate
python main.py
```

## 临时笔记

$env:HTTP_PROXY="http://127.0.0.1:10808"
$env:HTTPS_PROXY="http://127.0.0.1:10808"
# 注意:GEMINI_API_KEY 是敏感信息,已移除,请通过环境变量自行配置
$env:GEMINI_API_KEY="<你的_GEMINI_API_KEY>"
# 实时查看日志（中文 Windows 需 UTF-8，否则乱码）
.\tail_log.ps1
# 或手动指定编码 + 控制台 UTF-8：
# chcp 65001 > $null; Get-Content -Path log\agent_debug.log -Wait -Tail 50 -Encoding UTF8