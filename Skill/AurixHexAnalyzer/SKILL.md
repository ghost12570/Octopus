---
name: AurixHexAnalyzer
description: 专为 Infineon AURIX TC3xx 系列芯片打造的 UCB 区域配置分析技能，支持 HEX/SREC 文件数据提取、深度译码、自动化校验并生成专业分析报告。
---

# AurixHexAnalyzer 技能 🛠️⚡
- 本技能专为 Infineon AURIX TC3xx 系列芯片（如 TC397）打造，用于分析 `.hex` 或 `.srec` 十六进制文件，提取 `0xAF400000 - 0xAF405FFF` 范围内的 UCB (User Configuration Block) 区域配置数据，覆盖**全部 48 个 UCB 区块**（UCB00-UCB47），并结合官方芯片用户手册对启动、HSM、SOTA、PFlash/DFlash 保护、OTP/WOP、锁步核心等安全与系统配置进行深度的译码分析，同时内置**校验引擎**对 CRC、确认码、SWAPEN 一致性等进行自动化检查与锁板风险预警。
- 附带功能，可以提供UCB数据解析功能，当用户仅询问某个UCB信息而不是提供完整HEX/SREC文件时，则可以参考 `Skill/AurixHexAnalyzer/ucb_layout_details.md` 中的 UCB 物理布局细节，按需返回用户询问的该 UCB 的寄存器偏移、技术含义及校验结果。
- 当用户要求分析 HEX/SREC UCB文件时则激活该技能，并按照下述流程执行，生成专业分析报告（Excel/Markdown），并提供风险预警与总结信息。

## workflow
- **输入**：Intel HEX / SREC 文件（`.hex` / `.srec`），该文件由用户输入，若未输入必须要求用户提供文件路径
- **处理**：根据以下脚本输出一份专业分析报告，包含 UCB 全量译码、校验结果、风险预警等
- **输出**：Excel 报表（`.xlsx`）以及 Markdown 报表（`.md`），路径为当前工作目录tmp目录下，文件名格式： `<输入文件名>_UCB_Analysis_<时间戳>.xlsx`和 `<输入文件名>_UCB_Analysis_<时间戳>.md`，（文件命名必须用英文）
- **解读**：阅读Markdown 报表，查看 UCB 全量译码结果、校验结果、风险预警等信息，给出总结信息，若未生成则报错提示

## 可用脚本
- `Skill/AurixHexAnalyzer/aurix_hex_analyzer.py` -- 核心解析与译码脚本，零外部依赖（openpyxl 已内置于环境）。
  - **核心功能**：高效解析 Intel HEX / SREC 格式，提取 DFLASH0-UCB 区域（`0xAF400000 - 0xAF405FFF`，共 24KB），遍历全部 48 个 UCB 区块，按类别进行深度译码，自动生成专业分析报告并执行配置校验。
  - **双格式输出**：根据输出文件扩展名自动选择格式：
    - `.xlsx` -> 生成多 Sheet 高颜值 Excel 报表（带配色、自适应列宽、PASS/FAIL 条件着色）
    - `.md` -> 生成 Markdown 表格报告
    - 其他扩展名 -> 同时生成两种格式
  - **脚本调用**：
    ```bash
    # 自动命名输出（默认）：生成 <输入文件名>_UCB_Analysis_<时间戳>.xlsx
    python Skill/AurixHexAnalyzer/aurix_hex_analyzer.py <hex_or_srec_file_path>
    # 指定输出 Excel
    python Skill/AurixHexAnalyzer/aurix_hex_analyzer.py <hex_or_srec_file_path> output.xlsx
    # 指定输出 markdown
    python Skill/AurixHexAnalyzer/aurix_hex_analyzer.py <hex_or_srec_file_path> output.md
    # 同时指定输出 Excel 和 markdown ,不需要指定后缀即可生成Excel和markdown
    python Skill/AurixHexAnalyzer/aurix_hex_analyzer.py <hex_or_srec_file_path> 
    ```

## 全量 UCB 区块覆盖 (UCB00-UCB47)
| 类别 | UCB 索引 | 区块名称 | 说明 |
| :--- | :--- | :--- | :--- |
| **BMHD** | 0-3, 8-11 | UCB_BMHD0-3_ORIG/COPY | 引导模式头配置 (BMI/STAD/CRC/密码) |
| **SSW** | 4 | UCB_SSW | SSW启动软件配置 (含LBIST签名) |
| **USER** | 5 | UCB_USER | 用户数据 (UID/BOM/ADC校准) |
| **TEST** | 6 | UCB_TEST | 生产测试保护 |
| **HSMCFG** | 7 | UCB_HSMCFG | HSM安全模块引导配置 (HSMBOOTEN/SSWWAIT/HSMDX/BLKFLAN) |
| **REDSEC** | 12 | UCB_REDSEC | 冗余扇区激活配置 |
| **RETEST** | 15 | UCB_RETEST | 调试保护重测配置 |
| **PFLASH** | 16, 24 | UCB_PFLASH_ORIG/COPY | PFlash读/写保护 (PROCONPp0-p5 + 密码) |
| **DFLASH** | 17, 25 | UCB_DFLASH_ORIG/COPY | DFlash保护 (PROCONUSR/DF/RAM + 密码) |
| **DBG** | 18, 26 | UCB_DBG_ORIG/COPY | 调试接口保护 (PROCONDBG + 密码) |
| **HSM** | 19, 27 | UCB_HSM_ORIG/COPY | HSM保护配置 (PROCONHSM/CBS/CX0/CX1) |
| **HSMCOTP** | 20-21, 28-29 | UCB_HSMCOTP0/1_ORIG/COPY | HSM OTP保护 (含PROCONHSMCFG+CBS+CX+OTP) |
| **ECPRIO** | 22, 30 | UCB_ECPRIO_ORIG/COPY | 擦除计数优先级 (ECPRIOp0-p5 + 密码) |
| **SWAP** | 23, 31 | UCB_SWAP_ORIG/COPY | SOTA Bank交换 (16组MARKER/CONFIRMATION) |
| **OTP** | 32-39, 40-47 | UCB_OTP0-7_ORIG/COPY | PFlash OTP/WOP保护 + PROCONTP调谐保护 |

## 核心分析项
1. **UCB 确认状态** - 检查每个 UCB 的 CONFIRMATION 码（UNLOCKED/CONFIRMED/ERASED/ERRORED）
2. **BMHD 引导模式头** - BMI 译码 (PINDIS/HWCFG/LSENA/LBIST/CHSW) + STAD 启动地址 + CRC-32 校验 + BMHDID 校验
3. **HSM 安全模块** - UCB07 (HSMBOOTEN/SSWWAIT/HSMDX/BLKFLAN) + UCB19 (PROCONHSM/CBS/CX0/CX1) + UCB20/28 (HSMCOTP 全量寄存器)
4. **SOTA 双区切换** - 16 组 SWAP 条目扫描 (MARKER/ADDR/CONFIRMATION) + 当前分区判决
5. **OTP/WOP 保护 & PROCONTP** - PROCONOTPp0-p5 + PROCONWOPp0-p5 + PROCONTP 译码 (SWAPEN/BML/TP/CPUxDDIS)
6. **PFlash/DFlash/DBG 保护** - PROCONPp/PROCONDF/PROCONDBG + 密码区读取
7. **ECPRIO 擦除计数优先级** - ECPRIOp0-p5 扇区级优先级
8. **REDSEC 冗余扇区** - PFlash/DFlash 冗余激活状态

## 校验引擎 (Validation Engine)
自动执行以下校验并输出到末页 Sheet：
- **CRC-32 校验**：重新计算 BMHD 8 字节大端 CRC，与存储值比对 (PASS/FAIL)
- **BMHDID 校验**：验证是否为 0xB359
- **确认码校验**：检测 ERRORED 异常状态
- **SWAPEN 与 SWAP 标记一致性**：⚠️ 锁板风险预警！SWAPEN 使能但 UCB23/31 未写入 0x55/0xAA → CRITICAL
- **BMHD ORIG/COPY 一致性**：ORIG 与 COPY 数据是否匹配
- **HSM 配置完整性**：HSMBOOTEN 状态检查

## Excel 报表结构 📊
按 UCB 块类别动态分 Sheet：
1. **总览** - 关键信息摘要 (启动模式/HSM/SOTA/分区/校验统计) + 区块烧写状态一览
2. **BMHD引导模式头** - 22 列全量译码 (PASS/FAIL 条件着色)
3. **HSM引导配置** - UCB07 HSMBOOTEN/SSWWAIT/HSMDX/BLKFLAN
4. **HSM保护配置** - UCB19 PROCONHSM/CBS/CX0/CX1
5. **HSM-OTP保护** - UCB20/28 全量寄存器 (PROCONUSR/CBS/CX/OTP/HSMCFG)
6. **SOTA双区切换** - 16组SWAP条目 + 最终分区判决
7. **OTP保护与PROCONTP** - PROCONOTP/WOP + SWAPEN/BML/TP/CPUxDDIS
8. **PFLASH/DFLASH/DBG/ECPRIO/REDSEC** - 通用区块字段表
9. **校验结果** (末页) - 全部校验项 + 风险预警 (CRITICAL/WARN/PASS 着色)

## 详细参考
- 各 UCB 物理映射与寄存器偏移参见子文档 [ucb_layout_details.md](Skill/AurixHexAnalyzer/ucb_layout_details.md)