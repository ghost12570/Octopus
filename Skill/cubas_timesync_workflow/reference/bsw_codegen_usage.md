# BSW Code Generator —— AEEE Pro Headless 代码生成脚本

> 这是 `bsw_codegen.cmd`（也即 skill 内嵌那份 `scripts/bsw_codegen.cmd`）的官方使用说明，
> 由工程内的 Bosch 资深用户提供，作为 `timesync_codegen.py` / SKILL.md 的参考知识。
> LLM 排查 codegen 问题时优先参考此文档中的**常见问题**和**性能参考**段。

## 用途

不打开 AEEE Pro GUI，通过命令行直接触发 AUTOSAR BSW 模块的代码生成（StbM、Com、CanStack、Rte、EcuM 等）。适用于：

- 日常开发中快速重新生成某个模块代码
- 集成到 CI/CD 流水线
- 批量处理多个变体

## 前提条件

| 要求 | 说明 |
|---|---|
| Bosch Toolbase 已安装 | 默认探测 `C:\toolbase` / `D:\toolbase` / `E:\toolbase` / `%USERPROFILE%\toolbase`；也可设 `TB_HOMEDIR` 指向其他位置 |
| 已有 PVER 项目 | 包含 `.project`、`ecucvalue_files/`、`_metadata/` 和 BAMF 文件的完整 BSW 配置工程 |
| 操作系统 | Windows（CMD/BAT 脚本）|

## 用法

### 1. 快速生成单个模块代码(约 30 秒，推荐日常用)

```
bsw_codegen.cmd -cdgb rebuild -p "<PVER路径>" -m <变体名> -r <模块>_Validate,<模块>_Generate
```

**示例：生成 StbM 代码**

```
bsw_codegen.cmd -cdgb rebuild -p "C:\projects\MyECU\config\cubas\AEEE_mic_J6e" -m Zeekr_CC1E -r StbM_Validate,StbM_Generate
```

### 2. 只做配置验证(几秒，用于 check 配置是否合法)

```
bsw_codegen.cmd -cdgb rebuild -p "<PVER路径>" -m <变体名> -r <模块>_Validate
```

### 3. 完整构建(约 13 分钟，含编译链接)

```
bsw_codegen.cmd -cdgb rebuild -p "<PVER路径>" -m <变体名>
```

### 4. 查看自检信息和帮助

```
bsw_codegen.cmd
```

## 参数说明

| 参数 | 含义 | 示例值 |
|---|---|---|
| `-cdgb` | 调用 CDGB 构建引擎（注意：老的 `-bct` 已废弃） | 固定 |
| `rebuild` | 构建动作：`build`（增量）/ `rebuild`（clean+build）/ `clean` | `rebuild` |
| `-p <path>` | PVER 项目根目录（绝对路径，**AEEE workspace 层**） | `"C:\projects\MyECU\config\cubas\AEEE_mic_J6e"` |
| `-m <variant>` | 变体名（查 `_metadata/mic/variants.mic`） | `Zeekr_CC1E` |
| `-r <actions>` | **限定要执行的动作，逗号分隔**（关键优化参数） | `StbM_Validate,StbM_Generate` |

## 常用模块动作名对照表

**⚠ 命名并不统一**。BSW 模块在 `<PVER>/cubas/.../<Module>/*_BAMF.arxml` 里用 `<SHORT-NAME>` 声明每个 action 的 ID，**不同模块可能走不同命名套路**：

- oAW 模板实现的模块 → `<Module>_Validate` / `<Module>_Generate`（下划线套路）
- Java 类实现的模块 → `<Module>Validator` / `<Module>Generator`（类名套路，无下划线、带 or）

| 模块 | 用途 | 典型动作 | 命名套路 |
|---|---|---|---|
| **StbM** | 同步时间基 | `StbM_Validate,StbM_Generate` | oAW |
| **CanTSyn** | CAN 时间同步 | `CanTSynValidator,CanTSynGenerator` | Java（无下划线） |
| **CanIf** | CAN 接口 | `CanIf_Generate,CanIf_Generate_PB` | oAW |
| **Com** | 通信 | `Com_Generate_PB` | oAW |
| **PduR** | PDU 路由 | `PduR_Generate,PduR_Generate_PB` | oAW |
| **Dem** | 诊断事件 | `DemGenerator` | Java |
| **Dcm** | 诊断通信 | `DcmGenerator,DcmValidator` | Java |
| **Rte** | 运行时环境 | `RTARTE_Generate` | oAW |
| **NvM** | 非易失内存 | `NvM_ForwardServiceNeeds` | oAW |

**查找真实 action 名的权威方法**：直接打开模块的 BAMF 文件，例如

```
<PVER>/cubas/CanStack/CanTSyn/src-java/CanTSyn_BAMF.arxml
<PVER>/cubas/.../StbM/src/StbM_BAMF.arxml
```

里面每个 `<BUILD-ACTION>` 的 `<SHORT-NAME>` 就是可以喂给 `-r` 的 action ID。
也可先跑一次完整 `-cdgb rebuild`，在输出日志里搜索 `Execute action:` 确认。

**典型陷阱**：看到"CanTSyn"就写 `CanTSyn_Validate`——错。AEEE Pro 会回 `No Action or Cluster with id 'CanTSyn_Validate' found!`，真实 action 名是 `CanTSynValidator`（查 BAMF 就能确认）。

## 输出位置

构建成功后文件在：

```
<PVER>\_builds\<变体>\_out\
    <Module>_Cfg.c
    <Module>_Cfg.h
    <Module>_Externals.h
    <Module>_Cfg_Rte.h
    <Module>_Cfg_BSWMD.arxml
    <Module>_Cfg_SWCD.arxml
```

**构建日志** 在（失败时优先看这里）：

```
<PVER>\_builds\<变体>\_log\bsw\
<PVER>\_builds\<变体>\.buildframework\default\actionLogging\
```

## 返回值判断

| exit code | 含义 |
|---|---|
| `0` | 全部动作成功 |
| 非 0 | 至少一个动作失败，检查日志 |

## 工作原理(简版)

脚本做三件事：

1. **自动发现 Toolbase 环境** — 从 `dependencies.ini` 读取 AEEE Pro 的 178 个组件依赖，自动生成所有 `TB_*_HOME` 环境变量
2. **环境缓存** — 首次运行 ~1.4 秒，后续从缓存加载 ~1 秒（缓存在 `%TEMP%\tb_aeee_env_*.cache.cmd`）
3. **调用 aeee_pro.cmd** — 以 headless 模式传入参数，stdin 重定向 `< nul` 防止卡死

完整流程：

```
bsw_codegen.cmd
  → 设置 180+ 环境变量（来自缓存或 dependencies.ini）
  → aeee_pro.cmd
    → specialHeadless.cmd（-cdgb 专用路径）
      → eclipse.cmd
        → eclipsec.exe (headless Eclipse)
          → com.bosch.dgs.bfw.bld.application
            → oAW 引擎执行 <Module>_Validate.oaw / <Module>_Generate.oaw
              → 输出到 _builds\<变体>\_out\
```

## 高级选项

### 环境变量

| 变量名 | 作用 |
|---|---|
| `TB_HOMEDIR` | 指定 Toolbase 根目录（覆盖自动探测） |
| `TB_HEADLESS_NO_CLEANUP=1` | 跳过旧锁文件清理 |

### 特殊参数

| 参数 | 作用 |
|---|---|
| `--refresh-cache` | 强制重新探测环境（Toolbase 升级后用一次） |
| `-h` | 显示 aeee_pro 内置帮助 |

## 常见问题

**Q1: 跑 `-bct` 报错 "no longer available"？**  
A: `-bct` 已废弃，统一用 `-cdgb` 代替。

**Q2: 提示要指定 variant？**  
A: 查项目 `_metadata/mic/variants.mic`，或在不带 `-m` 时跑一次，CDGB 会列出所有可用变体。

**Q3: 构建卡死不返回？**  
A: 脚本已内置 `< nul` 防 pause，极少出现。如果真卡了，手动：

```
taskkill /F /IM eclipsec.exe
taskkill /F /IM cscript.exe
```

**Q4: "ECL_PLATFORM not initialized" 错误？**  
A: 缺少 Toolbase 组件。检查 `C:\toolbase\ecl_platform\` 是否存在；或跑 `bsw_codegen.cmd --refresh-cache` 刷新缓存。

**Q5: 每次都要等 1-2 分钟？**  
A: 只有第一次初始化慢，之后从缓存加载很快。如果每次都慢，检查 `%TEMP%` 目录权限是否正常。

**Q6: 不能同时开 GUI 和 headless？**  
A: 对，Toolbase 文档明确规定。关掉 AEEE Pro GUI 再用脚本；更不能同时跑两个 headless（只有一个 ConfProcess Perl 实例）。

## 性能参考

| 场景 | 耗时 |
|---|---|
| 环境初始化（首次） | ~1.4 秒 |
| 环境初始化（缓存命中） | ~1 秒 |
| 仅 StbM 验证 | ~30 秒 |
| 仅 StbM 生成（含依赖模块准备） | ~30 秒 |
| 完整构建（所有模块 + 编译 + 链接） | ~13 分钟 |

**实测加速**：完整构建 13 分钟 → 单模块生成 30 秒（**26x 提速**）。

## 文件结构(PVER 项目里必须有的)

```
<PVER>/
├── .project                                     ← Eclipse 项目标识
├── _metadata/
│   └── mic/
│       ├── variants.mic                         ← 变体定义
│       ├── types.mic
│       └── rules.mrf
├── ecucvalue_files/
│   ├── cubas_Variants/*.bamf                    ← 构建动作定义
│   └── cubas_Config/
│       └── <Module>_Cfg/cfg/base/*.arxml        ← 各模块配置
├── cubas/                                       ← BSW 模块源码池
└── _builds/                                     ← 输出目录（自动生成）
```

## 维护说明

- 脚本会从 `%TB_HOMEDIR%\aeee_pro\<ver>\_tbmeta\dependencies.ini` 自动读取依赖清单，**不硬编码版本**，Toolbase 升级后不用改脚本
- 升级 Toolbase 后运行一次 `bsw_codegen.cmd --refresh-cache` 刷新缓存即可