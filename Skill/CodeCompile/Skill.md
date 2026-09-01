---
name: CodeCompile
description: 该SKILL用于执行项目代码编译功能。当用户提到"编译"、"build"、"Build.bat"、"编译BL/BM/APP"、"编译TAIJI"、"编译Seres"、"编译TC37X/TC38X/TC39X"、"CUBAS"、"VECTOR"、"跑一下编译"、"build一下"等关键词时触发。描述了各项目的编译指令、参数说明、执行规范和禁令。
---

# 可以使用该SKILL执行代码编译的项目
- Seres IDC
- TAIJI (CHERY_IDC_T1J)

# 编译指令

## 项目：Seres IDC
- 编译 BL
command ：{ProjectPath}\Config\Autosar\build> ./Build.bat -p b -o bl -tc TC38X -bv CUBAS

- 编译 BM
command ：{ProjectPath}\Config\Autosar\build> ./Build.bat -p b -o bm -tc TC38X -bv CUBAS

- 编译 APP
command ：{ProjectPath}\Config\Autosar\build> ./Build.bat -p b -o app -tc TC38X -bv CUBAS

## 项目：TAIJI (CHERY_IDC_T1J)
- 项目路径：如果用户没有提供ProjectPath，则要询问，类似
  - "请提供项目路径（ProjectPath），例如：C:\TAIJI_0807"
  - "请提供项目路径（ProjectPath），例如：D:\Projects\TAIJI"
  - "请提供项目路径（ProjectPath），例如：E:\Work\TAIJI"
- 构建目录：{ProjectPath}\Config\Autosar\build
- 参数说明：
  - `-p` 项目代号：T1J
  - `-o` 分区：BL / BM / BLU
  - `-tc` 芯片类型：TC37X / TC38X / TC39X
  - `-bv` BSW供应商：CUBAS / VECTOR
- 编译指令示例：
  - 编译 BL + TC38X + CUBAS
    command ：C:\TAIJI_0807\Config\Autosar\build> .\Build.bat -p T1J -o BL -tc TC38X -bv CUBAS
  - 编译 BM + TC38X + VECTOR
    command ：C:\TAIJI_0807\Config\Autosar\build> .\Build.bat -p T1J -o BM -tc TC38X -bv VECTOR
- 完整组合（共 18 组）：
  - BL × (TC37X, TC38X, TC39X) × (CUBAS, VECTOR) = 6 组
  - BM × (TC37X, TC38X, TC39X) × (CUBAS, VECTOR) = 6 组
  - BLU × (TC37X, TC38X, TC39X) × (CUBAS, VECTOR) = 6 组
- Clean 指令（清除编译产物）：
  - 将 `-o` 参数替换为 `-c`，后面跟分区名（BL/BM/BLU），即为 clean 操作
  - 示例：C:\TAIJI_0807\Config\Autosar\build> .\Build.bat -p T1J -c BLU -tc TC38X -bv VECTOR
  - 通常 clean 前需确认用户意图，避免误删编译产物

# 核心原则（最高优先级）
- **本 Skill 仅执行编译，不做任何修改。** 不允许修改项目中的任何文件（包括 .c、.h、cmake、bat、py、xml 等）
- **编译成功或失败都是合法结果。** 目标是将编译跑完并报告结果，不追求必须编译通过
- **编译失败时，只总结错误原因并告知用户，不尝试修复、不修改代码、不重新编译**
- 如需修改代码再编译，必须由用户明确指示后才能执行

# 注意事项
- 编译前需要询问用户ProjectPath信息（若项目中已配置则无需再问）
- 编译时间可能比较久，比如APP可能会到30分钟，超时时间不要设置太短
- 不要修改build工具相关代码，比如build.bat、Action1_Build.py等文件
- 如果编译有报错使用弹窗通知工具通知用户，但是要继续接着编译。
- 创建定时器后就需要把finish_reason设置为STOP了，你就需要暂时停止工作

# 禁止事项
- **严禁修改 {ProjectPath} 目录下的任何文件**（write、edit、rename、delete 等操作一律禁止），read 除外
- 严禁修改编译工具，比如 **\build\ScriptLib\ 下所有文件
- 严禁对 {ProjectPath} 父目录以上层级的文件或者文件夹执行修改操作（write、edit、rename、delete等），read除外
- 严禁编译失败后自动修改代码重试
- 严禁创建、删除、重命名项目目录下的任何文件

# 工作流
1. 先根据用户指令判断正确编译指令，比如编译BL是 ./Build.bat -p T1J -o BL -tc TC38X -bv CUBAS
2. 记得在 build.bat 所在目录下执行指令
3. 编译结束后读取最后 200 行输出判断编译结果：
   - **成功**：向用户报告成功，包含项目、分区、芯片、BSW Vendor、耗时等关键信息
   - **失败**：提取并总结错误原因（具体报错文件、行号、错误信息），告知用户，**不做任何修改**
4. 多组批量编译时，所有组跑完后统一汇总报告

# 编译执行策略（重要）
## 后台执行 + 定时器轮询
- 编译时间较长（通常 1~30 分钟），**禁止使用 run_bash_command 同步阻塞等待**
- 必须使用 `process_manage` 的 `start` 动作在后台启动编译进程
- 启动后立即使用 `create_timer` 设置定时器（建议间隔 5 分钟 / 300 秒），到期自动唤醒检查编译状态
- 定时器 prompt 示例：`"请检查编译进程 {process_id} 的状态（process_manage status），读取 stdout 日志最后 200 行判断是否编译成功。若仍在编译则继续挂一个 5 分钟后的定时器；若已结束则汇总结果给用户。"`
- 若编译未完成则继续挂定时器，循环直到编译结束

## CUBAS 编译 TTY 问题（已知 Bug + 解决方案）
- **问题现象**：通过 Agent 的 `process_manage` 执行 CUBAS 编译时，`CubasToolInstall.bat` 报 rc=1，错误信息为 `'EM' is not recognized as an internal or external command`，导致编译中止
- **根因**：`tbexcmd`（Toolbase Client）输出 ANSI 颜色转义码（如 `\x1b[1;32m`），当输出走 pipe 或文件重定向（非 TTY）时，CMD 批处理解析器将转义码片段（`EM`、`M` 等）误当命令执行，污染了 `ERRORLEVEL`，触发 `CubasToolInstall.bat` 中 `if %ERRORLEVEL% NEQ 0 goto end` → rc=1
- **验证**：文件重定向（`stdout=open(file,'w')`）同样失败，必须是真实 TTY
- **解决方案**：使用 `subprocess.run(cmd, shell=True, cwd=BUILD_DIR, creationflags=subprocess.CREATE_NEW_CONSOLE)` 创建独立 Console 窗口，ANSI 码被终端正常消费，ERRORLEVEL 不再被干扰
- **注意**：此问题仅影响 CUBAS 供应商（因 CUBAS 工具链使用 tbexcmd），VECTOR 供应商不受影响
- **批量编译时的处理**：写 Python 脚本调用 `subprocess.run(..., creationflags=subprocess.CREATE_NEW_CONSOLE)` 串行执行各组编译，不要直接用 `process_manage` 跑 CUBAS 编译

## 编译完成通知
- 编译**成功**时，必须调用 `send_notification` 发送桌面弹窗通知，title 示例："✅ 编译成功"，message 包含项目、分区、芯片、BSW Vendor、耗时等信息
- 编译**失败**时，同样必须调用 `send_notification`，title 示例："❌ 编译失败"，message 包含失败原因摘要
- 多组批量编译全部完成后，汇总通知一次即可，title 示例："🏆 12组编译全部完成 (12/12 OK)"

# 批量编译最佳实践（TAIJI 项目专用）

## 日志文件命名规范
- 使用下划线连接指令参数：`{项目}_{分区}_{芯片}_{供应商}.txt`
- 示例：`T1J_BL_TC37X_CUBAS.txt`、`T1J_BLU_TC38X_VECTOR.txt`
- 不要使用 `compile_log_01.txt` 这种编号命名，无法直观对应指令

## CUBAS 日志捕获方案（已验证 ✅）
- **问题**：`CREATE_NEW_CONSOLE` 创建的独立控制台窗口输出无法被 Python 直接捕获（`subprocess.run` 的 `stdout/stderr` 参数无效）
- **解决方案**：`CREATE_NEW_CONSOLE` + `cmd /c` 内部重定向
  ```python
  # 正确方案（实测通过）：
  full_cmd = f'cmd /c "cd /d {BUILD_DIR} && {BUILD_CMD} > {LOG_FILE} 2>&1"'
  proc = subprocess.run(
      full_cmd,
      shell=True,
      stdin=subprocess.DEVNULL,  # 防止 pause 卡死
      timeout=TIMEOUT_SEC,
      creationflags=subprocess.CREATE_NEW_CONSOLE  # 真实 TTY
  )
  ```
- **原理**：
  - `CREATE_NEW_CONSOLE` 给子进程分配独立控制台（满足 CUBAS TTY 需求，ANSI 转义码被终端消费）
  - `cmd /c` 内部 `> log 2>&1` 在控制台级别重定向输出到文件
  - 窗口会弹出（可看到实时画面），但日志同时完整落盘
- **实测结果**：BL/TC37X/CUBAS 增量编译 83.6s，日志 7.3KB 完整捕获，包含 CMake → ninja → Build Success 全流程
- **VECTOR 方案**：直接用 `subprocess.run(cmd, stdout=f, stderr=subprocess.STDOUT)` 捕获，无需特殊处理

## 日志缓冲问题（已知 + 解决方案）
- **现象**：CUBAS 编译日志中，Python 层输出（Bosch Logo、Params、CMake/Compile 输出）全部堆积在日志末尾，而非按时间顺序分布
- **根因**：`> {log_file} 2>&1` 使 Python 子进程 stdout 变为文件重定向（非 TTY），CPython 自动切换为全缓冲模式（8KB buffer），所有 print 攒到进程结束才 flush。而 CMD/shell 层输出（Start build、工具下载等）是即时写入的
- **解决方案**：在 subprocess.run 的 env 中设置 `PYTHONUNBUFFERED=1`，强制 CPython 解释器启用行缓冲
  ```python
  ENV = os.environ.copy()
  ENV["PYTHONUNBUFFERED"] = "1"   # 强制行缓冲，日志实时落盘
  ENV["PYTHONIOENCODING"] = "utf-8"  # 防止中文输出编码崩溃
  # 传递给 subprocess.run(..., env=ENV)
  ```
- **原理**：`PYTHONUNBUFFERED` 由 CPython 解释器启动时自动读取（无需代码显式处理），所有继承该环境的 Python 子进程均生效，等价于 `python -u`
- **效果**：设置后 Logo、Params、编译输出按实际执行顺序写入日志，与终端交互一致
- **注意**：此变量仅影响日志落盘顺序，不影响编译结果和执行顺序

## 脚本模板（已验证 ✅）

本 Skill 目录下 `scripts/` 文件夹包含两套现成脚本，**直接复制使用，无需每次重写**：

| 脚本 | 用途 | 结果文件 |
|------|------|----------|
| `scripts/build_18.py` | 纯 18 组 BUILD（无 clean） | `result_build18.json` |
| `scripts/batch_build.py` | 18 组 CLEAN + 18 组 BUILD（完整重建） | `result.json` |

### 使用方法
1. 将脚本复制到 LOG_DIR（如 `C:\Users\HYG2SZH\taiji_build_logs\`）
2. 检查脚本顶部 `BUILD_DIR` / `LOG_DIR` 配置是否正确
3. 通过 `process_manage start` 后台启动（见下方 SOP）

### 脚本核心设计（已内置）
- CUBAS: `CREATE_NEW_CONSOLE` + `cmd /c` 内部重定向
- VECTOR: 标准管道捕获
- `PYTHONUNBUFFERED=1`: 日志实时落盘
- `PYTHONIOENCODING=utf-8`: 中文输出不崩溃
- `stdin=subprocess.DEVNULL`: 防止 Build.bat 里 pause 卡死
- 进度实时写入 JSON，供外部轮询
- 原子写文件（tmp + os.replace），避免读到半写状态

## 标准批量编译流程（SOP）

### Step 1：确认环境
示例：
```bash
dir C:\TAIJI_0807\Config\Autosar\build\Build.bat   # 确认构建目录存在
dir C:\Users\HYG2SZH\taiji_build_logs              # 确认日志目录存在
```

### Step 2：准备脚本
- 从本 Skill `scripts/` 目录复制 `build_18.py`（纯编译）或 `batch_build.py`（clean+编译）到 LOG_DIR
- 确认脚本内 `BUILD_DIR` 和 `LOG_DIR` 路径正确

### Step 3：后台启动
使用 `process_manage start`：
```python
{
  "action": "start",
  "command": "cd /d C:\\Users\\HYG2SZH\\taiji_build_logs && set PYTHONIOENCODING=utf-8 && python build_18.py > master_build18.log 2>&1",
  "cwd": "C:\\Users\\HYG2SZH\\taiji_build_logs"
}
```
记录返回的 `process_id`（如 `58bc8bd018`）

### Step 4：挂定时器轮询
```python
create_timer(
    delay_seconds=300,
    prompt="请检查编译进程 {process_id} 的状态（process_manage status），读取 result_build18.json 查看进度。若 status 仍为 running 则继续挂一个 5 分钟后的定时器；若已结束则读取 result_build18.json 汇总 18 组结果（成功/失败/耗时），调用 send_notification 发送桌面弹窗通知，并向用户报告最终结果。"
)
```

### Step 5：轮询检查（每次定时器唤醒执行）
1. `process_manage status` 确认进程是否还在跑
2. 读取 `result_build18.json` 查看 `done/success/failed` 计数
3. 若 `status == "running"`：报告当前进度，继续挂 5 分钟定时器
4. 若 `status == "finished"`：进入 Step 6

### Step 6：汇总报告 + 通知
1. 读取最终 result JSON，生成 18 组明细表（分区/芯片/供应商/耗时/状态）
2. 按分区汇总平均耗时
3. 调用 `send_notification` 发送桌面弹窗
4. 向用户输出完整结果表格

### 参考耗时（2026-08-25 实测）
| 分区 | CUBAS 单组 | VECTOR 单组 | 说明 |
|------|-----------|-------------|------|
| BL | 64~110s | 40~50s | 轻量，增量编译快 |
| BLU | 650~900s | 150~180s | 最重，CUBAS 工具链慢 |
| BM | 40~54s | 4~5s | 极快，VECTOR 几乎秒过 |
| **总计** | **~56min（18组）** | | 含 CUBAS 工具链初始化 |