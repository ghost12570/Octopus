---
name: TextFileMerger
description: 将指定目录下的文本文件递归合并为一个 Markdown 文件（带边界标识与 Gitignore 样式的过滤，默认生成在目标目录根目录下），并支持从合并后的 Markdown 文件中一键完整还原原始目录结构。
---

# TextFileMerger 技能 📁🔗

本技能可以递归扫描指定目录下的所有文本文件，将它们按路径标识包裹合并为一个单一的 Markdown 文件（**默认保存在您提供的扫描根目录内**），并且支持后续通过这个 Markdown 文件精确、无损地还原成原本的文件夹结构！合并时支持使用类似 `.gitignore` 的忽略规则来排除不必要的文件或目录。

## 核心任务与流程 🚀

1. **合并文件 (Merge)**：
   - 扫描目标目录，应用 `.ignore` 文件中的过滤规则。
   - 过滤非文本文件（如二进制、音视频等）。
   - **默认生成位置**：若未指定输出路径，会默认在待扫描源目录的根目录下生成名为 `<目录名>_merged.md` 的合并文件，并且在扫描时自动对该文件进行排除（防止循环吞噬）。
   - 将文本文件依次追加到 Markdown 文件，并带有开始和结束的边界注释标识，例如：
     `<!-- START_FILE: relative/path/to/file.txt -->`
     `<!-- END_FILE: relative/path/to/file.txt -->`
2. **还原文件 (Restore)**：
   - 读取 Markdown 文件，解析其中所有的边界标识。
   - 提取文件内容，自动创建相应的目录层次并一键写入。

## 可用工具与脚本 🛠️

- `text_file_merger.py` -- 核心 Python 脚本，包含 `merge` 和 `restore` 两个子命令。
  - 路径：`C:/Users/HYG2SZH/Desktop/My/MyTool/Octopus/Skill/TextFileMerger/text_file_merger.py`
  - 默认忽略文件：`C:/Users/HYG2SZH/Desktop/My/MyTool/Octopus/Skill/TextFileMerger/default.ignore`

### 命令行用法 💻

1. **合并目录（输出到源根目录下）：**
   ```bash
   python "C:/Users/HYG2SZH/Desktop/My/MyTool/Octopus/Skill/TextFileMerger/text_file_merger.py" merge --src <待扫描目录>
   ```
   *提示：如果不提供 `--out` 参数，将默认在 `<待扫描目录>` 下生成 `<待扫描目录名>_merged.md`！*

2. **合并目录（指定自定义输出路径）：**
   ```bash
   python "C:/Users/HYG2SZH/Desktop/My/MyTool/Octopus/Skill/TextFileMerger/text_file_merger.py" merge --src <待扫描目录> --out <输出的.md文件路径> --ignore <可选忽略规则文件>
   ```

3. **从合并文件还原目录：**
   ```bash
   python "C:/Users/HYG2SZH/Desktop/My/MyTool/Octopus/Skill/TextFileMerger/text_file_merger.py" restore --src <合并后的.md文件> --out <目标输出目录>
   ```

## 注意事项 ⚠️
- 合并脚本已经内置了防循环扫描机制，当输出文件生成在源根目录下时，脚本不会将生成的 `.md` 文件本身当作扫描对象，您可以放心使用！
- 默认的 `default.ignore` 排除掉了常见的临时、构建、编译和二进制文件（如 `.git/`, `.zip`, `.png` 等）。