# AURIX TC3xx UCB (User Configuration Block) 物理布局细节 📘

本子文档详述了 Data Flash 0 中的全部 48 个 UCB 区块物理地址映射、寄存器偏移及其代表的技术含义，供 `aurix_hex_analyzer.py` 及大模型按需读取参考。

---

## 1. 全量 UCB 地址映射表 (Table216)
AURIX TC3xx 的 UCB 区域位于 DFLASH0 的 `0xAF400000` 开始的 24KB 空间内。每个 UCB 区块固定大小为 512 字节：

| UCB 索引 | 地址范围 | 区块名称 | 类别 |
| :--- | :--- | :--- | :--- |
| UCB00 | AF40 0000 - 01FF | UCB_BMHD0_ORIG | BMHD |
| UCB01 | AF40 0200 - 03FF | UCB_BMHD1_ORIG | BMHD |
| UCB02 | AF40 0400 - 05FF | UCB_BMHD2_ORIG | BMHD |
| UCB03 | AF40 0600 - 07FF | UCB_BMHD3_ORIG | BMHD |
| UCB04 | AF40 0800 - 09FF | UCB_SSW | SSW |
| UCB05 | AF40 0A00 - 0BFF | UCB_USER | USER |
| UCB06 | AF40 0C00 - 0DFF | UCB_TEST | TEST |
| UCB07 | AF40 0E00 - 0FFF | UCB_HSMCFG | HSMCFG |
| UCB08 | AF40 1000 - 11FF | UCB_BMHD0_COPY | BMHD |
| UCB09 | AF40 1200 - 13FF | UCB_BMHD1_COPY | BMHD |
| UCB10 | AF40 1400 - 15FF | UCB_BMHD2_COPY | BMHD |
| UCB11 | AF40 1600 - 17FF | UCB_BMHD3_COPY | BMHD |
| UCB12 | AF40 1800 - 19FF | UCB_REDSEC | REDSEC |
| UCB13 | AF40 1A00 - 1BFF | Reserved | RESERVED |
| UCB14 | AF40 1C00 - 1DFF | Reserved | RESERVED |
| UCB15 | AF40 1E00 - 1FFF | UCB_RETEST | RETEST |
| UCB16 | AF40 2000 - 21FF | UCB_PFLASH_ORIG | PFLASH |
| UCB17 | AF40 2200 - 23FF | UCB_DFLASH_ORIG | DFLASH |
| UCB18 | AF40 2400 - 25FF | UCB_DBG_ORIG | DBG |
| UCB19 | AF40 2600 - 27FF | UCB_HSM_ORIG | HSM |
| UCB20 | AF40 2800 - 29FF | UCB_HSMCOTP0_ORIG | HSMCOTP |
| UCB21 | AF40 2A00 - 2BFF | UCB_HSMCOTP1_ORIG | HSMCOTP |
| UCB22 | AF40 2C00 - 2DFF | UCB_ECPRIO_ORIG | ECPRIO |
| UCB23 | AF40 2E00 - 2FFF | UCB_SWAP_ORIG | SWAP |
| UCB24 | AF40 3000 - 31FF | UCB_PFLASH_COPY | PFLASH |
| UCB25 | AF40 3200 - 33FF | UCB_DFLASH_COPY | DFLASH |
| UCB26 | AF40 3400 - 35FF | UCB_DBG_COPY | DBG |
| UCB27 | AF40 3600 - 37FF | UCB_HSM_COPY | HSM |
| UCB28 | AF40 3800 - 39FF | UCB_HSMCOTP0_COPY | HSMCOTP |
| UCB29 | AF40 3A00 - 3BFF | UCB_HSMCOTP1_COPY | HSMCOTP |
| UCB30 | AF40 3C00 - 3DFF | UCB_ECPRIO_COPY | ECPRIO |
| UCB31 | AF40 3E00 - 3FFF | UCB_SWAP_COPY | SWAP |
| UCB32 | AF40 4000 - 41FF | UCB_OTP0_ORIG | OTP |
| UCB33 | AF40 4200 - 43FF | UCB_OTP1_ORIG | OTP |
| UCB34 | AF40 4400 - 45FF | UCB_OTP2_ORIG | OTP |
| UCB35 | AF40 4600 - 47FF | UCB_OTP3_ORIG | OTP |
| UCB36 | AF40 4800 - 49FF | UCB_OTP4_ORIG | OTP |
| UCB37 | AF40 4A00 - 4BFF | UCB_OTP5_ORIG | OTP |
| UCB38 | AF40 4C00 - 4DFF | UCB_OTP6_ORIG | OTP |
| UCB39 | AF40 4E00 - 4FFF | UCB_OTP7_ORIG | OTP |
| UCB40 | AF40 5000 - 51FF | UCB_OTP0_COPY | OTP |
| UCB41 | AF40 5200 - 53FF | UCB_OTP1_COPY | OTP |
| UCB42 | AF40 5400 - 55FF | UCB_OTP2_COPY | OTP |
| UCB43 | AF40 5600 - 57FF | UCB_OTP3_COPY | OTP |
| UCB44 | AF40 5800 - 59FF | UCB_OTP4_COPY | OTP |
| UCB45 | AF40 5A00 - 5BFF | UCB_OTP5_COPY | OTP |
| UCB46 | AF40 5C00 - 5DFF | UCB_OTP6_COPY | OTP |
| UCB47 | AF40 5E00 - 5FFF | UCB_OTP7_COPY | OTP |

---

## 2. BMHD (UCB00-03 ORIG / UCB08-11 COPY)
| 偏移量 | 字段 | 说明 |
| :--- | :--- | :--- |
| +0x000 | BMI_BMHDID | BMI (低16位) + BMHDID (高16位, 应为 0xB359) |
| +0x004 | STAD | 启动跳转地址 (ABM模式: 备用头地址; Flash模式: 用户代码起始) |
| +0x008 | CRCBMHD | BMI头部 (offset 0x000-0x007) 的 CRC-32 校验值 |
| +0x00C | CRCBMHD_N | CRC 取反值 |
| +0x100~0x11C | PW0-PW7 | 256位密码保护 (仅 UCB00/UCB08 有，其他 BMHD 无密码) |
| +0x1F0 | CONFIRMATION | 32位确认码 |

### BMI 位定义:
- **PINDIS** [0]: 0=读取HWCFG引脚; 1=忽略引脚用BMI
- **HWCFG** [3:1]: 111=Flash启动; 110=ABM; 100=ASC/CAN BSL; 011=ASC BSL
- **LSENA0-3** [4-7]: CPU0-3 锁步监测使能
- **LBISTENA** [8]: 上电LBIST自检使能
- **CHSWENA** [11:9]: 101=禁用; 其他=使能

---

## 3. HSMCFG (UCB07)
| 偏移量 | 字段 | 说明 |
| :--- | :--- | :--- |
| +0x018 | PROCONHSMCFG | HSM引导配置寄存器 |
| +0x1F0 | CONFIRMATION | 确认码 |

### PROCONHSMCFG 位定义:
- **HSMBOOTEN** [0]: 1=HSM安全核心引导开启; 0=未开启
- **SSWWAIT** [1]: 1=SSW等待HSM释放后再跳转CPU0; 0=不等待
- **HSMDX** [2]: 1=DFLASH1被HSM独占; 0=共享
- **BLKFLAN** [3]: 1=禁止Flash分析功能; 0=允许

---

## 4. HSM (UCB19 ORIG / UCB27 COPY)
| 偏移量 | 字段 | 说明 |
| :--- | :--- | :--- |
| +0x000 | PROCONHSM | HSM保护配置 |
| +0x004 | PROCONHSMCBS | HSM代码引导扇区(CBS)保护 |
| +0x008 | PROCONHSMCX0 | HSM代码独占保护0 (CX0) |
| +0x00C | PROCONHSMCX1 | HSM代码独占保护1 (CX1) |
| +0x1F0 | CONFIRMATION | 确认码 |

---

## 5. HSMCOTP (UCB20/21 ORIG / UCB28/29 COPY)
| 偏移量 | 字段 | 说明 |
| :--- | :--- | :--- |
| +0x000 | PROCONUSR | 用户保护配置 |
| +0x004 | PROCONHSMCBS | HSM代码引导扇区保护 |
| +0x008 | PROCONHSMCX0 | HSM代码独占保护0 |
| +0x00C | PROCONHSMCX1 | HSM代码独占保护1 |
| +0x010 | PROCONHSMCOTP0 | HSM OTP保护0 |
| +0x014 | PROCONHSMCOTP1 | HSM OTP保护1 |
| +0x018 | PROCONHSMCFG | HSM引导配置 (与UCB07含义相同!) |
| +0x1F0 | CONFIRMATION | 确认码 |

> **注意**: UCB20/28 中的 PROCONHSMCFG (+0x018) 与 UCB07 中的是同一个寄存器含义。分析时应同时检查两处。

---

## 6. SWAP (UCB23 ORIG / UCB31 COPY)
| 偏移量 | 字段 | 说明 |
| :--- | :--- | :--- |
| +0x000+x*0x10 | MARKERLx | SWAP标记 (x=0-15): 0x55=STD(A区); 0xAA=ALT(B区) |
| +0x004+x*0x10 | MARKERHx | 对应MARKERL的系统地址 (确认指针) |
| +0x008+x*0x10 | CONFIRMATIONLx | 确认码: 0x57B5327F=CONFIRMED |
| +0x00C+x*0x10 | CONFIRMATIONHx | 确认码高字 |
| +0x100~0x11C | PW0-PW7 | 256位密码保护 |
| +0x1F0 | CONFIRMATION | 区块级确认码 |

---

## 7. OTP (UCB32-39 ORIG / UCB40-47 COPY)
| 偏移量 | 字段 | 说明 |
| :--- | :--- | :--- |
| +0x000+p*0x20 | PROCONOTPp0-p5 | PFlash Bank p 的 OTP保护 (p=0-5, 每组32扇区) |
| +0x100+p*0x20 | PROCONWOPp0-p5 | PFlash Bank p 的 WOP保护 |
| +0x1E8 | PROCONTP | 调谐保护寄存器 (仅 OTP0 有效) |
| +0x1F0 | CONFIRMATION | 确认码 |

### PROCONTP 位定义 (Table155):
| 位域 | 字段 | 说明 |
| :--- | :--- | :--- |
| [17:16] | SWAPEN | SOTA使能: 00=Disabled; 01/10/11=Enabled |
| [9:8] | BML | 启动模式锁: 00=Standard; 01/10/11=Restricted |
| [0] | TP | 调谐保护: 1=Enabled; 0=Disabled |
| [23:18] | CPU0-5 DDIS | CPUx直连LPB访问禁止: 1=Disabled |

---

## 8. PFLASH (UCB16 ORIG / UCB24 COPY)
| 偏移量 | 字段 | 说明 |
| :--- | :--- | :--- |
| +0x000+p*0x04 | PROCONPp0-p5 | PFlash Bank p 保护 (S0-S191) |
| +0x0C0 | PROCONPF | PFlash全局保护配置 |
| +0x100~0x11C | PW0-PW7 | 256位密码保护 |
| +0x1F0 | CONFIRMATION | 确认码 |

---

## 9. DFLASH (UCB17 ORIG / UCB25 COPY)
| 偏移量 | 字段 | 说明 |
| :--- | :--- | :--- |
| +0x000 | PROCONUSR | 用户保护配置 |
| +0x004 | PROCONDF | DFlash保护配置 |
| +0x008 | PROCONRAM | RAM保护配置 |
| +0x100~0x11C | PW0-PW7 | 256位密码保护 |
| +0x1F0 | CONFIRMATION | 确认码 |

---

## 10. DBG (UCB18 ORIG / UCB26 COPY)
| 偏移量 | 字段 | 说明 |
| :--- | :--- | :--- |
| +0x000 | PROCONDBG | 调试接口保护配置 (OCDSDIS/DBGIFLCK) |
| +0x100~0x11C | PW0-PW7 | 256位密码保护 |
| +0x1F0 | CONFIRMATION | 确认码 |

---

## 11. ECPRIO (UCB22 ORIG / UCB30 COPY)
| 偏移量 | 字段 | 说明 |
| :--- | :--- | :--- |
| +0x000+p*0x04 | ECPRIOp0-p5 | PFlash Bank p 擦除计数优先级 (S0-S191) |
| +0x100~0x11C | PW0-PW7 | 256位密码保护 |
| +0x1F0 | CONFIRMATION | 确认码 |

---

## 12. REDSEC (UCB12) - 特殊双确认码
| 偏移量 | 字段 | 说明 |
| :--- | :--- | :--- |
| +0x1F0 | CONFIRMATION_ORIG | 冗余扇区确认码(原始) - 出厂为CONFIRMED |
| +0x1F8 | CONFIRMATION_COPY | 冗余扇区确认码(备份) |

---

## 13. SSW (UCB04) - 特殊双确认码
| 偏移量 | 字段 | 说明 |
| :--- | :--- | :--- |
| +0x8E8 | SCU_LBISTCTRL3_BODY0 | LBIST签名 (BODY=0) |
| +0x8EC | SCU_LBISTCTRL3_BODY1 | LBIST签名 (BODY=1) |
| +0x960 | SCU_LBISTCTRL0 | LBIST配置A-CTRL0 |
| +0x964 | SCU_LBISTCTRL1 | LBIST配置A-CTRL1 |
| +0x968 | SCU_LBISTCTRL2 | LBIST配置A-CTRL2 |
| +0x9F0 | CONFIRMATION_ORIG | SSW确认码(原始) |
| +0x9F8 | CONFIRMATION_COPY | SSW确认码(备份) |

---

## 14. 确认码定义
| 确认码 | 状态 | 含义 |
| :--- | :--- | :--- |
| 0x43211234 | UNLOCKED | 出厂交付状态，配置已生效但未锁定保护，仍可修改 |
| 0x57B5327F | CONFIRMED | 已锁定保护，配置已生效且不可修改 |
| 0x00000000 | ERASED | 全擦除态，未配置 |
| 其他 | ERRORED | 异常值，配置可能已损坏 |

> **关键**: UNLOCKED 和 CONFIRMED 都是有效状态，SSW 启动时都会采用配置。区别仅在于是否锁定保护。

---

## 15. 锁板风险预警规则
当 PROCONTP.SWAPEN 使能 (值 != 0x0) 时:
- UCB23 (SWAP_ORIG) 和 UCB31 (SWAP_COPY) 必须至少有一个写入了有效 MARKER (0x55 或 0xAA)
- 如果两者都缺少有效 MARKER -> **CRITICAL 锁板风险**：下次复位后芯片进入 SOTA 模式但找不到有效 Bank Swap 配置，可能导致无法启动
- 建议最佳实践: ORIG 和 COPY 都配置有效标记