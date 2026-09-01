---
name: SourceFileClassify
description: 该SKILL用于执行对C代码的模块进行分类，描述了分类脚本执行时的指导和禁令
---

# 脚本位置
- Path：Skill/SourceFileClassify/extract_files.py

# 脚本用法
---
## 🛠️ 参数详解

| 命令行参数 | 参数全称 | 参数说明 | 示例值 |
| :--- | :--- | :--- | :--- |
| **`-j`** | `--json_path` | `compile_commands.json` 文件的**绝对路径** | `C:\...\compile_commands.json` |
| **`--project_code`** | `--project_code` | 自定义项目代号（用于 Excel 文件名前缀，空格会自动转换为下划线） | `Seres` 或 `Seres_Project` |
| **`--branch_code`** | `--branch_code` | 具体软件分支代号（用于 Excel 文件名中缀） | `BM` 或 `BL` 或 `APP` |

Example：
### 🎯 运行参数示例

如果您在命令行（PowerShell / CMD）中运行该脚本，可以这样输入：

```cmd
python Skill/SourceFileClassify/extract_files.py -j "C:\Seres_Project_0703\Config\Autosar\build\Build_SERES_CDC_B_TC38X_BL_release_Cubas\compile_commands.json" --project_code "Seres" --branch_code "BM"
```

### 📂 参数拆解说明：
* **`-j`**: `C:\Seres_Project_0703\Config\Autosar\build\Build_SERES_CDC_B_TC38X_BL_release_Cubas\compile_commands.json`   *(直接指向编译生成的 json 完整路径)*
* **`--project_code`**: `Seres` *(项目代号)*
* **`--branch_code`**: `BM` *(具体软件分支)*
---

### Workflow
1. 运行改脚本前先问用户指定的`compile_commands.json`路径，项目代码和分支代码，也可以从用户提供的文件名路径里去提取项目代码和分支代码，若无法提取则提示用户输入
2. 运行脚本后，脚本会读取`compile_commands.json`文件，
3. 之后会根据文件内容对源文件和头文件进行分类，并生成一个Excel文件，文件名格式为：
   ```
   {project_code}_{branch_code}_ModuleSource_{timestamp}.xlsx
   ```