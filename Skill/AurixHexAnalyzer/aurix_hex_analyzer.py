#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""
AurixHexAnalyzer - 解析/译码 Infineon AURIX TC3xx 系列芯片 UCB (User Configuration Block)。
覆盖全部 48 个 UCB 区块 (UCB00-UCB47)，支持 Excel (.xlsx) 与 Markdown (.md) 双格式输出。
新增：校验引擎 (CRC/确认码/SWAPEN一致性/锁板风险预警)。
"""

import os
import sys
import struct
import zlib

# =====================================================================
# 常量定义
# =====================================================================
UcbBaseAddress = 0xAF400000       # UCB 区域起始物理地址
UcbBlockSize   = 0x200            # 每个 UCB 区块大小: 512 字节
UcbTotalBlocks = 48               # UCB00 ~ UCB47
UcbRegionEnd   = UcbBaseAddress + UcbTotalBlocks * UcbBlockSize  # 0xAF406000

# CONFIRMATION 码定义
CONFIRMED_CODE = 0x57B5327F       # CONFIRMED: 已锁定保护，不可修改
UNLOCKED_CODE  = 0x43211234       # UNLOCKED: 出厂交付状态，配置已生效但未锁定
ERASED_CODE    = 0x00000000       # ERASED: 全擦除态

# =====================================================================
# 全量 UCB 区块映射表 (UCB00 ~ UCB47)
# 依据手册 Table216 OnChipBus Address Map of User Configuration Blocks
# 每项: (ucb_index, short_name, category, description_cn)
# category 用于 Sheet 分组: BMHD / SSW / USER / TEST / HSMCFG / REDSEC / RETEST
#                          PFLASH / DFLASH / DBG / HSM / HSMCOTP / ECPRIO / SWAP / OTP
# =====================================================================
UCB_MAP = {
    0:  ("UCB_BMHD0_ORIG",    "BMHD",     "引导模式头0原始配置"),
    1:  ("UCB_BMHD1_ORIG",    "BMHD",     "引导模式头1原始配置"),
    2:  ("UCB_BMHD2_ORIG",    "BMHD",     "引导模式头2原始配置"),
    3:  ("UCB_BMHD3_ORIG",    "BMHD",     "引导模式头3原始配置"),
    4:  ("UCB_SSW",           "SSW",      "SSW启动软件配置(含LBIST)"),
    5:  ("UCB_USER",          "USER",     "用户数据(UID/BOM/ADC校准)"),
    6:  ("UCB_TEST",          "TEST",     "生产测试保护"),
    7:  ("UCB_HSMCFG",        "HSMCFG",   "HSM安全模块引导配置(HSMBOOTEN/SSWWAIT/HSMDX)"),
    8:  ("UCB_BMHD0_COPY",    "BMHD",     "引导模式头0备份副本"),
    9:  ("UCB_BMHD1_COPY",    "BMHD",     "引导模式头1备份副本"),
    10: ("UCB_BMHD2_COPY",    "BMHD",     "引导模式头2备份副本"),
    11: ("UCB_BMHD3_COPY",    "BMHD",     "引导模式头3备份副本"),
    12: ("UCB_REDSEC",        "REDSEC",   "冗余扇区激活配置"),
    13: ("Reserved",          "RESERVED", "保留(未定义)"),
    14: ("Reserved",          "RESERVED", "保留(未定义)"),
    15: ("UCB_RETEST",        "RETEST",   "调试保护重测配置"),
    16: ("UCB_PFLASH_ORIG",   "PFLASH",   "PFlash读/写保护原始配置"),
    17: ("UCB_DFLASH_ORIG",   "DFLASH",   "DFlash保护原始配置"),
    18: ("UCB_DBG_ORIG",      "DBG",      "调试接口保护原始配置"),
    19: ("UCB_HSM_ORIG",      "HSM",      "HSM保护配置原始(PROCONHSM/CBS/CX0)"),
    20: ("UCB_HSMCOTP0_ORIG", "HSMCOTP",  "HSM OTP保护0原始(PROCONHSMCFG等)"),
    21: ("UCB_HSMCOTP1_ORIG", "HSMCOTP",  "HSM OTP保护1原始"),
    22: ("UCB_ECPRIO_ORIG",   "ECPRIO",   "擦除计数优先级原始配置"),
    23: ("UCB_SWAP_ORIG",     "SWAP",     "SOTA Bank交换原始配置"),
    24: ("UCB_PFLASH_COPY",   "PFLASH",   "PFlash读/写保护备份副本"),
    25: ("UCB_DFLASH_COPY",   "DFLASH",   "DFlash保护备份副本"),
    26: ("UCB_DBG_COPY",      "DBG",      "调试接口保护备份副本"),
    27: ("UCB_HSM_COPY",      "HSM",      "HSM保护配置备份副本"),
    28: ("UCB_HSMCOTP0_COPY", "HSMCOTP",  "HSM OTP保护0备份副本"),
    29: ("UCB_HSMCOTP1_COPY", "HSMCOTP",  "HSM OTP保护1备份副本"),
    30: ("UCB_ECPRIO_COPY",   "ECPRIO",   "擦除计数优先级备份副本"),
    31: ("UCB_SWAP_COPY",     "SWAP",     "SOTA Bank交换备份副本"),
    32: ("UCB_OTP0_ORIG",     "OTP",      "PFlash OTP/WOP保护0原始+PROCONTP"),
    33: ("UCB_OTP1_ORIG",     "OTP",      "PFlash OTP/WOP保护1原始"),
    34: ("UCB_OTP2_ORIG",     "OTP",      "PFlash OTP/WOP保护2原始"),
    35: ("UCB_OTP3_ORIG",     "OTP",      "PFlash OTP/WOP保护3原始"),
    36: ("UCB_OTP4_ORIG",     "OTP",      "PFlash OTP/WOP保护4原始"),
    37: ("UCB_OTP5_ORIG",     "OTP",      "PFlash OTP/WOP保护5原始"),
    38: ("UCB_OTP6_ORIG",     "OTP",      "PFlash OTP/WOP保护6原始"),
    39: ("UCB_OTP7_ORIG",     "OTP",      "PFlash OTP/WOP保护7原始"),
    40: ("UCB_OTP0_COPY",     "OTP",      "PFlash OTP/WOP保护0备份+PROCONTP"),
    41: ("UCB_OTP1_COPY",     "OTP",      "PFlash OTP/WOP保护1备份"),
    42: ("UCB_OTP2_COPY",     "OTP",      "PFlash OTP/WOP保护2备份"),
    43: ("UCB_OTP3_COPY",     "OTP",      "PFlash OTP/WOP保护3备份"),
    44: ("UCB_OTP4_COPY",     "OTP",      "PFlash OTP/WOP保护4备份"),
    45: ("UCB_OTP5_COPY",     "OTP",      "PFlash OTP/WOP保护5备份"),
    46: ("UCB_OTP6_COPY",     "OTP",      "PFlash OTP/WOP保护6备份"),
    47: ("UCB_OTP7_COPY",     "OTP",      "PFlash OTP/WOP保护7备份"),
}

# Sheet 分组顺序 (用于 Excel 报表排序)
SHEET_ORDER = ["BMHD", "HSMCFG", "HSM", "HSMCOTP", "SWAP", "OTP",
               "PFLASH", "DFLASH", "DBG", "ECPRIO", "REDSEC", "SSW", "USER", "TEST", "RETEST", "RESERVED"]

# =====================================================================
# HEX / SREC 解析器
# =====================================================================
def loadHexOrSrec(filePath):
    """解析 Intel HEX 或 Motorola SREC 文件，返回 {addr: byte} 字典。"""
    memory = {}
    with open(filePath, "r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            if line.startswith(":"):
                # Intel HEX 格式
                byteCount = int(line[1:3], 16)
                addr = int(line[3:7], 16)
                recType = int(line[7:9], 16)
                if recType == 0:  # Data record
                    dataHex = line[9:9 + byteCount * 2]
                    for i, b in enumerate(bytes.fromhex(dataHex)):
                        memory[addr + i] = b
            elif line.startswith("S"):
                # Motorola SREC 格式
                stype = line[1]
                if stype not in ("1", "2", "3"):
                    continue
                addrLen = {"1": 4, "2": 6, "3": 8}[stype]
                addr = int(line[4:4 + addrLen], 16)
                dataHex = line[4 + addrLen:-2]
                for i, b in enumerate(bytes.fromhex(dataHex)):
                    memory[addr + i] = b
    return memory


def getU32(memory, addr):
    """从小端字节序内存字典中读取 32 位无符号整数。"""
    if all(a in memory for a in (addr, addr + 1, addr + 2, addr + 3)):
        return struct.unpack("<I", bytes([memory[addr], memory[addr+1],
                                          memory[addr+2], memory[addr+3]]))[0]
    return None


def getU32BigEndian(memory, addr):
    """从大端字节序读取 32 位无符号整数 (用于 BMHD CRC 计算)。"""
    if all(a in memory for a in (addr, addr + 1, addr + 2, addr + 3)):
        return struct.unpack(">I", bytes([memory[addr], memory[addr+1],
                                          memory[addr+2], memory[addr+3]]))[0]
    return None


def getConfirmationState(confCode):
    """译码 UCB 确认状态。"""
    if confCode is None:
        return "N/A (未读取到数据)"
    if confCode == UNLOCKED_CODE:
        return "UNLOCKED (出厂交付状态，配置已生效但未锁定保护，仍可修改)"
    if confCode == CONFIRMED_CODE:
        return "CONFIRMED (已锁定保护，配置已生效且不可修改)"
    if confCode == ERASED_CODE:
        return "ERASED (全擦除态，未配置)"
    return f"ERRORED (异常值 0x{confCode:08X}，配置可能损坏)"


def isBlockPopulated(memory, blockIdx):
    """检查某个 UCB 区块是否有非空数据。"""
    base = UcbBaseAddress + blockIdx * UcbBlockSize
    return any(a in memory for a in range(base, base + UcbBlockSize))

# =====================================================================
# 结构化分析引擎 (Structured Analysis Engine)
# =====================================================================

def analyzeBMHD(memory, blockIdx):
    """解析 BMHD 引导模式头区块 (UCB00-03 ORIG / UCB08-11 COPY)。"""
    base = UcbBaseAddress + blockIdx * UcbBlockSize
    bmiBmhdId = getU32(memory, base + 0x000)  # BMI + BMHDID (低16位=BMI, 高16位=BMHDID)
    stad = getU32(memory, base + 0x004)        # 启动跳转地址
    crcBmhd = getU32(memory, base + 0x008)     # 存储的 CRC
    crcBmhdN = getU32(memory, base + 0x00C)    # 存储的 CRC 取反
    conf = getU32(memory, base + 0x1F0)

    bmi = bmiBmhdId & 0xFFFF if bmiBmhdId is not None else None
    bmhdId = (bmiBmhdId >> 16) & 0xFFFF if bmiBmhdId is not None else None

    # BMHDID 校验
    bmhdIdOk = (bmhdId == 0xB359) if bmhdId is not None else False

    # CRC-32 重新计算 (对 offset 0x000-0x007 共 8 字节大端)
    crcCalc = None
    crcOk = False
    if bmiBmhdId is not None and stad is not None:
        crcData = bytes([
            (bmiBmhdId >> 24) & 0xFF, (bmiBmhdId >> 16) & 0xFF,
            (bmiBmhdId >> 8) & 0xFF, bmiBmhdId & 0xFF,
            (stad >> 24) & 0xFF, (stad >> 16) & 0xFF,
            (stad >> 8) & 0xFF, stad & 0xFF
        ])
        crcCalc = zlib.crc32(crcData) & 0xFFFFFFFF
        crcOk = (crcCalc == crcBmhd)

    # CRC_N 校验 (应为 CRC 的按位取反)
    crcNOk = False
    if crcBmhd is not None and crcBmhdN is not None:
        crcNOk = (crcBmhdN == (~crcBmhd & 0xFFFFFFFF))

    # BMI 位域解析
    pindis = bmi & 0x0001 if bmi is not None else None
    hwcfg = (bmi >> 1) & 0x0007 if bmi is not None else None
    lsena = [(bmi >> (4 + i)) & 0x0001 for i in range(4)] if bmi is not None else [None] * 4
    lbistena = (bmi >> 8) & 0x0001 if bmi is not None else None
    chswena = (bmi >> 9) & 0x0007 if bmi is not None else None

    hwcfgMap = {
        0x7: "Internal Start from Flash (自内部PFlash启动)",
        0x6: "Alternate Boot Mode (ABM 备用引导)",
        0x4: "Generic Bootstrap Loader (ASC/CAN BSL)",
        0x3: "ASC Bootstrap Loader (ASC BSL)",
    }

    # 读取密码区 (仅 UCB00 有密码, 其他 BMHD 无)
    hasPassword = (blockIdx in (0, 8))
    passwords = []
    if hasPassword:
        for i in range(8):
            pw = getU32(memory, base + 0x100 + i * 4)
            passwords.append(f"0x{pw:08X}" if pw is not None else "N/A")

    return {
        "block_idx": blockIdx,
        "block_name": UCB_MAP[blockIdx][0],
        "bmi_bmhdid": f"0x{bmiBmhdId:08X}" if bmiBmhdId is not None else "N/A",
        "bmi": f"0x{bmi:04X}" if bmi is not None else "N/A",
        "bmhdid": f"0x{bmhdId:04X}" if bmhdId is not None else "N/A",
        "bmhdid_ok": bmhdIdOk,
        "stad": f"0x{stad:08X}" if stad is not None else "N/A",
        "crc_stored": f"0x{crcBmhd:08X}" if crcBmhd is not None else "N/A",
        "crc_n_stored": f"0x{crcBmhdN:08X}" if crcBmhdN is not None else "N/A",
        "crc_calc": f"0x{crcCalc:08X}" if crcCalc is not None else "N/A",
        "crc_ok": crcOk,
        "crc_n_ok": crcNOk,
        "conf_code": f"0x{conf:08X}" if conf is not None else "N/A",
        "conf_state": getConfirmationState(conf),
        "pindis": "Disabled (忽略HWCFG引脚)" if pindis else ("Enabled (读取HWCFG引脚)" if pindis is not None else "N/A"),
        "hwcfg": hwcfgMap.get(hwcfg, f"Reserved/Invalid (0x{hwcfg:X})") if hwcfg is not None else "N/A",
        "lsena": ["使能" if x else "禁用" for x in lsena],
        "lbistena": "开启" if lbistena else ("禁用" if lbistena is not None else "N/A"),
        "chswena": "禁用" if chswena == 0x5 else ("使能" if chswena is not None else "N/A"),
        "has_password": hasPassword,
        "passwords": passwords,
    }


def analyzeHSMCFG(memory, blockIdx):
    """解析 UCB07 (UCB_HSMCFG) - HSM 安全模块引导配置。
    寄存器 DMU_SP_PROCONHSMCFG 位于 offset 0x018 (相对于 UCB07 基址)。
    位定义: HSMBOOTEN[0], SSWWAIT[1], HSMDX[2], BLKFLAN[3]
    """
    base = UcbBaseAddress + blockIdx * UcbBlockSize
    # PROCONHSMCFG 在 UCB07 的 offset 0x018
    proconHsmCfg = getU32(memory, base + 0x018)
    conf = getU32(memory, base + 0x1F0)

    hsmInfo = {
        "block_idx": blockIdx,
        "block_name": UCB_MAP[blockIdx][0],
        "proconhsmcfg": f"0x{proconHsmCfg:08X}" if proconHsmCfg is not None else "N/A",
        "conf_code": f"0x{conf:08X}" if conf is not None else "N/A",
        "conf_state": getConfirmationState(conf),
        "hsmbooten": "N/A",
        "sswwait": "N/A",
        "hsmdx": "N/A",
        "blkflan": "N/A",
    }

    if proconHsmCfg is not None:
        hsmBootEn = proconHsmCfg & 0x1
        sswWait = (proconHsmCfg >> 1) & 0x1
        hsmDx = (proconHsmCfg >> 2) & 0x1
        blkFlan = (proconHsmCfg >> 3) & 0x1

        hsmInfo["hsmbooten"] = "Enabled (HSM安全核心引导已开启)" if hsmBootEn else "Disabled (HSM引导未开启)"
        hsmInfo["sswwait"] = "Enabled (SSW等待HSM释放后再跳转CPU0)" if sswWait else "Disabled (SSW不等待HSM)"
        hsmInfo["hsmdx"] = "Enabled (DFLASH1被HSM独占)" if hsmDx else "Disabled (DFLASH1主核与HSM共享)"
        hsmInfo["blkflan"] = "Enabled (禁止Flash分析功能)" if blkFlan else "Disabled (Flash分析功能可用)"

    return hsmInfo


def analyzeHSM(memory, blockIdx):
    """解析 UCB19/27 (UCB_HSM_ORIG/COPY) - HSM 保护配置。
    寄存器: PROCONHSM (offset+0x000), PROCONHSMCBS (offset+0x004),
            PROCONHSMCX0 (offset+0x008), PROCONHSMCX1 (offset+0x00C)
    """
    base = UcbBaseAddress + blockIdx * UcbBlockSize
    proconHsm = getU32(memory, base + 0x000)
    proconHsmCbs = getU32(memory, base + 0x004)
    proconHsmCx0 = getU32(memory, base + 0x008)
    proconHsmCx1 = getU32(memory, base + 0x00C)
    conf = getU32(memory, base + 0x1F0)

    return {
        "block_idx": blockIdx,
        "block_name": UCB_MAP[blockIdx][0],
        "proconhsm": f"0x{proconHsm:08X}" if proconHsm is not None else "N/A",
        "proconhsmcbs": f"0x{proconHsmCbs:08X}" if proconHsmCbs is not None else "N/A",
        "proconhsmcx0": f"0x{proconHsmCx0:08X}" if proconHsmCx0 is not None else "N/A",
        "proconhsmcx1": f"0x{proconHsmCx1:08X}" if proconHsmCx1 is not None else "N/A",
        "conf_code": f"0x{conf:08X}" if conf is not None else "N/A",
        "conf_state": getConfirmationState(conf),
    }


def analyzeHSMCOTP(memory, blockIdx):
    """解析 UCB20/21/28/29 (UCB_HSMCOTP0/1_ORIG/COPY) - HSM OTP 保护配置。
    寄存器: PROCONUSR (0x000), PROCONHSMCBS (0x004), PROCONHSMCX0 (0x008),
            PROCONHSMCX1 (0x00C), PROCONHSMCOTP0 (0x010), PROCONHSMCOTP1 (0x014),
            PROCONHSMCFG (0x018)
    注意: UCB20/28 中的 PROCONHSMCFG 与 UCB07 中的是同一个寄存器含义!
    """
    base = UcbBaseAddress + blockIdx * UcbBlockSize
    proconUsr = getU32(memory, base + 0x000)
    proconHsmCbs = getU32(memory, base + 0x004)
    proconHsmCx0 = getU32(memory, base + 0x008)
    proconHsmCx1 = getU32(memory, base + 0x00C)
    proconHsmCotp0 = getU32(memory, base + 0x010)
    proconHsmCotp1 = getU32(memory, base + 0x014)
    proconHsmCfg = getU32(memory, base + 0x018)  # HSMBOOTEN/SSWWAIT/HSMDX
    conf = getU32(memory, base + 0x1F0)

    hsmBootEn = hsmDx = sswWait = blkFlan = None
    if proconHsmCfg is not None:
        hsmBootEn = proconHsmCfg & 0x1
        sswWait = (proconHsmCfg >> 1) & 0x1
        hsmDx = (proconHsmCfg >> 2) & 0x1
        blkFlan = (proconHsmCfg >> 3) & 0x1

    return {
        "block_idx": blockIdx,
        "block_name": UCB_MAP[blockIdx][0],
        "proconusr": f"0x{proconUsr:08X}" if proconUsr is not None else "N/A",
        "proconhsmcbs": f"0x{proconHsmCbs:08X}" if proconHsmCbs is not None else "N/A",
        "proconhsmcx0": f"0x{proconHsmCx0:08X}" if proconHsmCx0 is not None else "N/A",
        "proconhsmcx1": f"0x{proconHsmCx1:08X}" if proconHsmCx1 is not None else "N/A",
        "proconhsmcotp0": f"0x{proconHsmCotp0:08X}" if proconHsmCotp0 is not None else "N/A",
        "proconhsmcotp1": f"0x{proconHsmCotp1:08X}" if proconHsmCotp1 is not None else "N/A",
        "proconhsmcfg": f"0x{proconHsmCfg:08X}" if proconHsmCfg is not None else "N/A",
        "hsmbooten": ("Enabled (HSM引导已开启)" if hsmBootEn else "Disabled (HSM引导未开启)") if hsmBootEn is not None else "N/A",
        "sswwait": ("Enabled (SSW等待HSM)" if sswWait else "Disabled (SSW不等待)") if sswWait is not None else "N/A",
        "hsmdx": ("Enabled (DFLASH1独占)" if hsmDx else "Disabled (DFLASH1共享)") if hsmDx is not None else "N/A",
        "blkflan": ("Enabled (禁止分析)" if blkFlan else "Disabled (分析可用)") if blkFlan is not None else "N/A",
        "conf_code": f"0x{conf:08X}" if conf is not None else "N/A",
        "conf_state": getConfirmationState(conf),
    }


def analyzeSWAP(memory, blockIdx):
    """解析 UCB23/31 (UCB_SWAP_ORIG/COPY) - SOTA Bank 交换配置。
    16 组条目: MARKERLx (0x000+x*0x10), MARKERHx (0x004+x*0x10),
                CONFIRMATIONLx (0x008+x*0x10), CONFIRMATIONHx (0x00C+x*0x10)
    """
    base = UcbBaseAddress + blockIdx * UcbBlockSize
    conf = getU32(memory, base + 0x1F0)

    entries = []
    for x in range(16):
        markerL = getU32(memory, base + x * 0x10)
        markerH = getU32(memory, base + 0x004 + x * 0x10)
        confL = getU32(memory, base + 0x008 + x * 0x10)
        confH = getU32(memory, base + 0x00C + x * 0x10)

        # 跳过全空条目
        if markerL is None or markerL == 0x00000000:
            continue

        # 译码 MARKER
        markerMode = "ERASED (擦除态)"
        if markerL == 0x00000055:
            markerMode = "STD (标准地址映射, SWAP_A)"
        elif markerL == 0x000000AA:
            markerMode = "ALT (备用地址映射, SWAP_B)"

        # CONFIRMATIONL 译码
        confLState = "ERASED (未确认)"
        if confL == 0x57B5327F:
            confLState = "CONFIRMED (已确认生效)"
        elif confL == 0x00000000:
            confLState = "ERASED (未确认)"

        entries.append({
            "index": x,
            "markerL": f"0x{markerL:08X}",
            "markerH": f"0x{markerH:08X}" if markerH is not None else "N/A",
            "confL": f"0x{confL:08X}" if confL is not None else "N/A",
            "confH": f"0x{confH:08X}" if confH is not None else "N/A",
            "mode": markerMode,
            "confL_state": confLState,
        })

    # 判定最终分区
    finalRegion = "Default (默认A区)"
    finalMap = "Standard Address Map (默认)"
    if entries:
        last = entries[-1]
        if "STD" in last["mode"]:
            finalRegion = "A (Active Region A)"
            finalMap = "Standard Address Map (标准映射)"
        elif "ALT" in last["mode"]:
            finalRegion = "B (Active Region B)"
            finalMap = "Alternate Address Map (备用映射)"

    return {
        "block_idx": blockIdx,
        "block_name": UCB_MAP[blockIdx][0],
        "entries": entries,
        "final_region": finalRegion,
        "final_map": finalMap,
        "conf_code": f"0x{conf:08X}" if conf is not None else "N/A",
        "conf_state": getConfirmationState(conf),
    }


def analyzeOTP(memory, blockIdx):
    """解析 UCB32-47 (UCB_OTP0-7_ORIG/COPY) - PFlash OTP/WOP 保护 + PROCONTP。
    PROCONOTPp0-p5: offset 0x000 + p*0x20 (每组覆盖32个扇区)
    PROCONWOPp0-p5: offset 0x100 + p*0x20
    PROCONTP: offset 0x1E8 (仅 OTP0 即 UCB32/UCB40 有效)
    """
    base = UcbBaseAddress + blockIdx * UcbBlockSize
    conf = getU32(memory, base + 0x1F0)
    isOrig = (blockIdx < 40)
    otpIdx = (blockIdx - 32) if isOrig else (blockIdx - 40)
    role = "ORIG" if isOrig else "COPY"

    # PROCONOTPp0-p5
    otpProts = []
    for p in range(6):
        val = getU32(memory, base + p * 0x20)
        otpProts.append({
            "bank": f"PF{p}", "sectors": f"S{p*32}-S{p*32+31}",
            "value": f"0x{val:08X}" if val is not None else "N/A",
            "active": val is not None and val != 0x00000000 and val != 0xFFFFFFFF,
        })

    # PROCONWOPp0-p5
    wopProts = []
    for p in range(6):
        val = getU32(memory, base + 0x100 + p * 0x20)
        wopProts.append({
            "bank": f"PF{p}", "sectors": f"S{p*32}-S{p*32+31}",
            "value": f"0x{val:08X}" if val is not None else "N/A",
            "active": val is not None and val != 0x00000000 and val != 0xFFFFFFFF,
        })

    # PROCONTP (仅 OTP0 有实际意义)
    proconTp = getU32(memory, base + 0x1E8)
    tpInfo = None
    if proconTp is not None and otpIdx == 0:
        swapen = (proconTp >> 16) & 0x3
        bml = (proconTp >> 8) & 0x3
        tpBit = proconTp & 0x1
        cpuDdis = [(proconTp >> (18 + i)) & 0x1 for i in range(6)]

        # SWAPEN: 00=Disabled, 01/10=Enabled, 11=Reserved(手册写Enabled)
        swapenStr = "Enabled (SOTA已使能)" if swapen in (1, 2, 3) else "Disabled (SOTA未使能)"
        bmlStr = "Standard (标准启动流程)" if bml == 0 else "Restricted (受限启动流程)"
        tpStr = "Enabled (调谐保护已开启)" if tpBit == 1 else "Disabled (调谐保护未开启)"

        tpInfo = {
            "value": f"0x{proconTp:08X}",
            "swapen_raw": f"0x{swapen:X}",
            "swapen": swapenStr,
            "bml_raw": f"0x{bml:X}",
            "bml": bmlStr,
            "tp_raw": f"0x{tpBit:X}",
            "tp": tpStr,
            "cpu_ddis": ["Disabled (禁止LPB)" if d else "Enabled (允许LPB)" for d in cpuDdis],
        }

    return {
        "block_idx": blockIdx, "block_name": UCB_MAP[blockIdx][0],
        "otp_index": otpIdx, "role": role,
        "otp_protections": otpProts, "wop_protections": wopProts,
        "procon_tp": tpInfo,
        "conf_code": f"0x{conf:08X}" if conf is not None else "N/A",
        "conf_state": getConfirmationState(conf),
    }


def analyzeGenericBlock(memory, blockIdx, fields):
    """通用区块解析器: 按字段偏移表读取寄存器值。
    fields = [(short_name, offset, description), ...]
    """
    base = UcbBaseAddress + blockIdx * UcbBlockSize
    conf = getU32(memory, base + 0x1F0)
    result = {
        "block_idx": blockIdx, "block_name": UCB_MAP[blockIdx][0],
        "fields": [], "conf_code": f"0x{conf:08X}" if conf is not None else "N/A",
        "conf_state": getConfirmationState(conf),
    }
    for shortName, offset, desc in fields:
        val = getU32(memory, base + offset)
        result["fields"].append({
            "name": shortName, "offset": f"0x{offset:03X}",
            "value": f"0x{val:08X}" if val is not None else "N/A",
            "desc": desc,
        })
    return result


# PFLASH 字段表 (UCB16/24)
PFLASH_FIELDS = [
    ("PROCONPp0", 0x000, "PFp 保护 S0-S31"), ("PROCONPp1", 0x004, "PFp 保护 S32-S63"),
    ("PROCONPp2", 0x008, "PFp 保护 S64-S95"), ("PROCONPp3", 0x00C, "PFp 保护 S96-S127"),
    ("PROCONPp4", 0x010, "PFp 保护 S128-S159"), ("PROCONPp5", 0x014, "PFp 保护 S160-S191"),
    ("PROCONPF", 0x0C0, "PFlash 全局保护配置"),
] + [(f"PW{i}", 0x100 + i * 4, f"密码 PW{i}") for i in range(8)]

# DFLASH 字段表 (UCB17/25)
DFLASH_FIELDS = [
    ("PROCONUSR", 0x000, "用户保护配置"), ("PROCONDF", 0x004, "DFlash 保护配置"),
    ("PROCONRAM", 0x008, "RAM 保护配置"),
] + [(f"PW{i}", 0x100 + i * 4, f"密码 PW{i}") for i in range(8)]

# DBG 字段表 (UCB18/26)
DBG_FIELDS = [("PROCONDBG", 0x000, "调试接口保护配置")] + \
             [(f"PW{i}", 0x100 + i * 4, f"密码 PW{i}") for i in range(8)]

# ECPRIO 字段表 (UCB22/30)
ECPRIO_FIELDS = [(f"ECPRIOp{p}", p * 0x04, f"PFp 擦除计数优先级 S{p*32}-S{p*32+31}") for p in range(6)] + \
                [(f"PW{i}", 0x100 + i * 4, f"密码 PW{i}") for i in range(8)]

# REDSEC 字段表 (UCB12) - 特殊: 有 ORIG 和 COPY 两个确认码
REDSEC_FIELDS = [
    ("CONFIRMATION_ORIG", 0x1F0, "冗余扇区确认码(原始)"),
    ("CONFIRMATION_COPY", 0x1F8, "冗余扇区确认码(备份)"),
]

# SSW 字段表 (UCB04) - 特殊: 有 ORIG 和 COPY 两个确认码
SSW_FIELDS = [
    ("SCU_LBISTCTRL3_BODY0", 0x8E8, "LBIST签名(BODY=0)"),
    ("SCU_LBISTCTRL3_BODY1", 0x8EC, "LBIST签名(BODY=1)"),
    ("SCU_LBISTCTRL0", 0x960, "LBIST配置A-CTRL0"),
    ("SCU_LBISTCTRL1", 0x964, "LBIST配置A-CTRL1"),
    ("SCU_LBISTCTRL2", 0x968, "LBIST配置A-CTRL2"),
    ("CONFIRMATION_ORIG", 0x9F0, "SSW确认码(原始)"),
    ("CONFIRMATION_COPY", 0x9F8, "SSW确认码(备份)"),
]

# USER 字段表 (UCB05)
USER_FIELDS = [
    ("UID0", 0x000, "芯片唯一标识符 UID[31:0]"), ("UID1", 0x004, "芯片唯一标识符 UID[63:32]"),
    ("UID2", 0x008, "芯片唯一标识符 UID[95:64]"), ("UID3", 0x00C, "芯片唯一标识符 UID[127:96]"),
    ("BOM", 0x010, "物料清单(封装/焊线/球材)"),
]

# TEST 字段表 (UCB06)
TEST_FIELDS = [("PROCONTEST", 0x000, "生产测试保护配置")]

# RETEST 字段表 (UCB15)
RETEST_FIELDS = [("PROCONRET", 0x000, "调试保护重测配置")]

# =====================================================================
# 主分析编排器 (Main Analysis Orchestrator)
# =====================================================================
def analyzeAllUcbs(memory):
    """遍历全部 48 个 UCB 区块，按类别分组进行深度译码。"""
    result = {"overview": [], "bmhd": [], "hsmcfg": [], "hsm": [],
              "hsmcotp": [], "swap": [], "otp": [], "generic": {}}

    for blockIdx in range(UcbTotalBlocks):
        if not isBlockPopulated(memory, blockIdx):
            continue
        base = UcbBaseAddress + blockIdx * UcbBlockSize
        shortName, category, desc = UCB_MAP[blockIdx]
        conf = getU32(memory, base + 0x1F0)
        # REDSEC 和 SSW 有特殊的双确认码
        if category == "REDSEC":
            confOrig = getU32(memory, base + 0x1F0)
            confCopy = getU32(memory, base + 0x1F8)
            confStr = f"ORIG={getConfirmationState(confOrig)} | COPY={getConfirmationState(confCopy)}"
        elif category == "SSW":
            confOrig = getU32(memory, base + 0x9F0)
            confCopy = getU32(memory, base + 0x9F8)
            confStr = f"ORIG={getConfirmationState(confOrig)} | COPY={getConfirmationState(confCopy)}"
        else:
            confStr = getConfirmationState(conf)

        # 总览表
        result["overview"].append({
            "block_id": f"UCB{blockIdx:02d}",
            "address": f"0x{base:08X}",
            "short_name": shortName,
            "category": category,
            "description": desc,
            "conf_state": confStr,
        })

        # 按类别深度解析
        if category == "BMHD":
            result["bmhd"].append(analyzeBMHD(memory, blockIdx))
        elif category == "HSMCFG":
            result["hsmcfg"].append(analyzeHSMCFG(memory, blockIdx))
        elif category == "HSM":
            result["hsm"].append(analyzeHSM(memory, blockIdx))
        elif category == "HSMCOTP":
            result["hsmcotp"].append(analyzeHSMCOTP(memory, blockIdx))
        elif category == "SWAP":
            result["swap"].append(analyzeSWAP(memory, blockIdx))
        elif category == "OTP":
            result["otp"].append(analyzeOTP(memory, blockIdx))
        elif category in ("PFLASH", "DFLASH", "DBG", "ECPRIO", "REDSEC", "SSW", "USER", "TEST", "RETEST"):
            fieldMap = {
                "PFLASH": PFLASH_FIELDS, "DFLASH": DFLASH_FIELDS, "DBG": DBG_FIELDS,
                "ECPRIO": ECPRIO_FIELDS, "REDSEC": REDSEC_FIELDS, "SSW": SSW_FIELDS,
                "USER": USER_FIELDS, "TEST": TEST_FIELDS, "RETEST": RETEST_FIELDS,
            }
            if category not in result["generic"]:
                result["generic"][category] = []
            result["generic"][category].append(analyzeGenericBlock(memory, blockIdx, fieldMap[category]))

    return result


# =====================================================================
# 校验引擎 (Validation Engine)
# =====================================================================
def runValidationChecks(data, memory):
    """执行全面校验: CRC/确认码/SWAPEN一致性/锁板风险预警。"""
    checks = []

    # --- 1. BMHD CRC 校验 ---
    for bmhd in data["bmhd"]:
        name = bmhd["block_name"]
        if not bmhd["crc_ok"]:
            checks.append({
                "severity": "ERROR", "category": "CRC校验",
                "block": name,
                "item": "BMHD CRC-32 校验",
                "result": f"FAIL (存储={bmhd['crc_stored']}, 计算={bmhd['crc_calc']})",
                "detail": "CRC校验失败! BMI头部数据可能已损坏，SSW启动时可能拒绝此BMHD配置!",
            })
        else:
            checks.append({
                "severity": "PASS", "category": "CRC校验",
                "block": name,
                "item": "BMHD CRC-32 校验",
                "result": f"PASS ({bmhd['crc_stored']})",
                "detail": "CRC校验通过，BMI头部数据完整。",
            })
        # CRC_N 校验
        if not bmhd["crc_n_ok"]:
            checks.append({
                "severity": "WARN", "category": "CRC校验",
                "block": name,
                "item": "BMHD CRC_N 校验",
                "result": f"FAIL (CRC_N={bmhd['crc_n_stored']}, 期望=~CRC)",
                "detail": "CRC取反值校验失败，建议检查数据完整性。",
            })

    # --- 2. BMHDID 校验 ---
    for bmhd in data["bmhd"]:
        if not bmhd["bmhdid_ok"]:
            checks.append({
                "severity": "ERROR", "category": "BMHDID校验",
                "block": bmhd["block_name"],
                "item": "BMHDID 标识校验",
                "result": f"FAIL (期望=0xB359, 实际={bmhd['bmhdid']})",
                "detail": "BMHDID不等于0xB359! 此BMHD将被SSW视为无效!",
            })

    # --- 3. 确认码校验 ---
    for ov in data["overview"]:
        state = ov["conf_state"]
        if "ERRORED" in state:
            checks.append({
                "severity": "ERROR", "category": "确认码校验",
                "block": ov["block_id"],
                "item": "UCB确认状态",
                "result": "ERRORED",
                "detail": f"{ov['block_id']} ({ov['short_name']}) 确认码异常! 配置可能已损坏!",
            })

    # --- 4. SWAPEN 与 SWAP 标记一致性检查 (锁板风险预警) ---
    # 检查 PROCONTP.SWAPEN 是否使能
    swapenEnabled = False
    for otp in data["otp"]:
        if otp.get("procon_tp") and "Enabled" in otp["procon_tp"]["swapen"]:
            swapenEnabled = True
            break

    if swapenEnabled:
        # SWAPEN 使能了，检查 UCB23/UCB31 是否有有效的 SWAP 标记
        swapOrigValid = False
        swapCopyValid = False
        for sw in data["swap"]:
            hasValidEntry = False
            for entry in sw["entries"]:
                if entry["markerL"] in ("0x00000055", "0x000000AA"):
                    hasValidEntry = True
                    break
            if "ORIG" in sw["block_name"].upper():
                swapOrigValid = hasValidEntry
            elif "COPY" in sw["block_name"].upper():
                swapCopyValid = hasValidEntry

        if not swapOrigValid and not swapCopyValid:
            checks.append({
                "severity": "CRITICAL", "category": "锁板风险",
                "block": "UCB23/UCB31",
                "item": "SWAPEN已使能但SWAP标记缺失",
                "result": "CRITICAL RISK",
                "detail": "⚠️ 锁板风险! PROCONTP.SWAPEN已使能(SOTA模式开启)，但UCB23和UCB31中"
                          "均未写入有效的MARKER(0x55或0xAA)! "
                          "下次复位后芯片将进入SOTA模式但找不到有效的Bank Swap配置，"
                          "可能导致芯片无法正常启动(锁板)! "
                          "建议: 在UCB23和UCB31的Entry 0写入0x00000055(选A区)或0x000000AA(选B区)!",
            })
        elif not swapOrigValid:
            checks.append({
                "severity": "CRITICAL", "category": "锁板风险",
                "block": "UCB23",
                "item": "SWAP_ORIG缺少有效SWAP标记",
                "result": "CRITICAL RISK",
                "detail": "⚠️ 锁板风险! SWAPEN已使能，但UCB23(SWAP_ORIG)未写入有效MARKER。"
                          "虽然UCB31(COPY)有备份，但ORIG缺失有效标记导致系统丧失冗余保护机制，"
                          "极易因备份损坏造成整板永久死锁! 强烈建议补全 UCB23 的有效 SWAP 标记!",
            })
        elif not swapCopyValid:
            checks.append({
                "severity": "CRITICAL", "category": "锁板风险",
                "block": "UCB31",
                "item": "SWAP_COPY缺少有效SWAP标记",
                "result": "CRITICAL RISK",
                "detail": "⚠️ 锁板风险! SWAPEN已使能，但UCB31(SWAP_COPY)未写入有效MARKER。"
                          "虽然UCB23(ORIG)有配置，但COPY缺失有效标记导致系统丧失冗余保护机制，"
                          "极易因主区损坏造成整板永久死锁! 强烈建议补全 UCB31 的有效 SWAP 标记以提高可靠性!",
            })
        else:
            checks.append({
                "severity": "PASS", "category": "锁板风险",
                "block": "UCB23/UCB31",
                "item": "SWAPEN与SWAP标记一致性",
                "result": "PASS",
                "detail": "SWAPEN已使能且UCB23/UCB31均配置了有效SWAP标记，一致性检查通过。",
            })

    # --- 5. BMHD ORIG/COPY 一致性检查 ---
    for i in range(4):
        origIdx = i
        copyIdx = i + 8
        origBmhd = next((b for b in data["bmhd"] if b["block_idx"] == origIdx), None)
        copyBmhd = next((b for b in data["bmhd"] if b["block_idx"] == copyIdx), None)
        if origBmhd and copyBmhd:
            if origBmhd["bmi_bmhdid"] != copyBmhd["bmi_bmhdid"]:
                checks.append({
                    "severity": "WARN", "category": "ORIG/COPY一致性",
                    "block": f"UCB{origIdx:02d}/UCB{copyIdx:02d}",
                    "item": f"BMHD{i} ORIG与COPY数据一致性",
                    "result": "MISMATCH",
                    "detail": f"BMHD{i}的ORIG({origBmhd['bmi_bmhdid']})与COPY({copyBmhd['bmi_bmhdid']})数据不一致!",
                })

    # --- 6. HSM 配置完整性检查 ---
    hsmCfgBlock = next((h for h in data["hsmcfg"]), None)
    hsmcotpBlock = next((h for h in data["hsmcotp"] if "HSMCOTP0" in h["block_name"]), None)
    if hsmcotpBlock and hsmcotpBlock["hsmbooten"] != "N/A":
        if "Enabled" in hsmcotpBlock["hsmbooten"]:
            checks.append({
                "severity": "PASS", "category": "HSM配置",
                "block": hsmcotpBlock["block_name"],
                "item": "HSM引导使能状态",
                "result": "ENABLED",
                "detail": "HSM安全核心引导已开启(HSMBOOTEN=1)。",
            })
        else:
            checks.append({
                "severity": "INFO", "category": "HSM配置",
                "block": hsmcotpBlock["block_name"] if hsmcotpBlock else "UCB07/UCB20",
                "item": "HSM引导使能状态",
                "result": "DISABLED",
                "detail": "HSM安全核心引导未开启(HSMBOOTEN=0)。如果文件名包含'withHSM'，请确认HSMBOOTEN是否需要使能。",
            })

    return checks


# =====================================================================
# 关键信息摘要提取 (Summary Extraction)
# =====================================================================
def extractSummary(data, checks):
    """提取关键信息用于 Sheet1 总览。"""
    summary = []

    # 启动模式
    bmhd0 = next((b for b in data["bmhd"] if b["block_idx"] == 0), None)
    if bmhd0:
        summary.append({"item": "启动模式 (HWCFG)", "value": bmhd0["hwcfg"], "note": "BMI解析"})
        summary.append({"item": "启动跳转地址 (STAD)", "value": bmhd0["stad"], "note": "CPU0跳转目标"})
        summary.append({"item": "PINDIS (引脚禁用)", "value": bmhd0["pindis"], "note": ""})
        summary.append({"item": "CPU0锁步 (Lockstep)", "value": bmhd0["lsena"][0], "note": ""})
        summary.append({"item": "LBIST自检", "value": bmhd0["lbistena"], "note": "上电自检"})
        summary.append({"item": "CHSW安全自检", "value": bmhd0["chswena"], "note": ""})
        summary.append({"item": "BMHD CRC校验", "value": "PASS ✅" if bmhd0["crc_ok"] else "FAIL ❌", "note": bmhd0["crc_stored"]})

    # HSM 状态
    hsmEnabled = False
    hsmSource = "N/A"
    for hc in data["hsmcotp"]:
        if "Enabled" in hc["hsmbooten"]:
            hsmEnabled = True
            hsmSource = hc["block_name"]
            break
    if not hsmEnabled:
        for hc in data["hsmcfg"]:
            if "Enabled" in hc["hsmbooten"]:
                hsmEnabled = True
                hsmSource = hc["block_name"]
                break
    summary.append({"item": "HSM安全模块", "value": "使能 ✅" if hsmEnabled else "未使能 ❌",
                    "note": f"来源: {hsmSource}" if hsmEnabled else "HSMBOOTEN=0"})

    # SOTA / SWAP 状态
    swapenEnabled = False
    for otp in data["otp"]:
        if otp.get("procon_tp") and "Enabled" in otp["procon_tp"]["swapen"]:
            swapenEnabled = True
            summary.append({"item": "SOTA使能 (SWAPEN)", "value": "Enabled ✅", "note": otp["procon_tp"]["swapen"]})
            break
    if not swapenEnabled:
        summary.append({"item": "SOTA使能 (SWAPEN)", "value": "Disabled ❌", "note": "SOTA未使能"})

    # 当前分区
    swapOrig = next((s for s in data["swap"] if "ORIG" in s["block_name"]), None)
    if swapOrig:
        summary.append({"item": "当前运行分区", "value": swapOrig["final_region"], "note": swapOrig["final_map"]})

    # 确认状态统计
    unlockedCount = sum(1 for ov in data["overview"] if "UNLOCKED" in ov["conf_state"])
    confirmedCount = sum(1 for ov in data["overview"] if "CONFIRMED" in ov["conf_state"])
    erroredCount = sum(1 for ov in data["overview"] if "ERRORED" in ov["conf_state"])
    summary.append({"item": "UCB区块总数", "value": str(len(data["overview"])), "note": f"UNLOCKED={unlockedCount}, CONFIRMED={confirmedCount}, ERRORED={erroredCount}"})

    # 校验结果统计
    criticalCount = sum(1 for c in checks if c["severity"] == "CRITICAL")
    errorCount = sum(1 for c in checks if c["severity"] == "ERROR")
    warnCount = sum(1 for c in checks if c["severity"] == "WARN")
    passCount = sum(1 for c in checks if c["severity"] == "PASS")
    summary.append({"item": "校验结果", "value": f"PASS={passCount}, WARN={warnCount}, ERROR={errorCount}, CRITICAL={criticalCount}",
                    "note": "详见下方配置校验表"})

    return summary

# =====================================================================
# Excel 报表生成器 (Excel Report Generator)
# =====================================================================
def generateExcelReport(data, checks, summary, outputPath):
    """生成多 Sheet 高颜值 Excel 报表。"""
    import openpyxl
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side

    # --- 样式常量 ---
    TitleFont  = Font(name="Segoe UI", size=14, bold=True, color="FFFFFF")
    HeaderFont = Font(name="Segoe UI", size=10, bold=True, color="FFFFFF")
    CellFont   = Font(name="Segoe UI", size=10, color="333333")
    BoldFont   = Font(name="Segoe UI", size=10, bold=True, color="1F4E78")
    PassFont   = Font(name="Segoe UI", size=10, bold=True, color="008000")
    FailFont   = Font(name="Segoe UI", size=10, bold=True, color="CC0000")
    WarnFont   = Font(name="Segoe UI", size=10, bold=True, color="FF8C00")
    CritFont   = Font(name="Segoe UI", size=11, bold=True, color="FFFFFF")

    TitleFill   = PatternFill(start_color="1F4E78", end_color="1F4E78", fill_type="solid")
    HeaderFill  = PatternFill(start_color="2F5597", end_color="2F5597", fill_type="solid")
    AltFill     = PatternFill(start_color="D6E4F0", end_color="D6E4F0", fill_type="solid")
    SectionFill = PatternFill(start_color="E2EFDA", end_color="E2EFDA", fill_type="solid")
    PassFill    = PatternFill(start_color="C6EFCE", end_color="C6EFCE", fill_type="solid")
    FailFill    = PatternFill(start_color="FFC7CE", end_color="FFC7CE", fill_type="solid")
    WarnFill    = PatternFill(start_color="FFEB9C", end_color="FFEB9C", fill_type="solid")
    CritFill    = PatternFill(start_color="CC0000", end_color="CC0000", fill_type="solid")

    CenterAlign = Alignment(horizontal="center", vertical="center", wrap_text=True)
    LeftAlign   = Alignment(horizontal="left", vertical="center", wrap_text=True)
    ThinBorder  = Border(
        left=Side(style="thin", color="B0B0B0"), right=Side(style="thin", color="B0B0B0"),
        top=Side(style="thin", color="B0B0B0"), bottom=Side(style="thin", color="B0B0B0"),
    )

    def applyHeader(ws, headers, row):
        for col, text in enumerate(headers, 1):
            c = ws.cell(row=row, column=col, value=text)
            c.font = HeaderFont; c.fill = HeaderFill; c.alignment = CenterAlign; c.border = ThinBorder

    def applyRow(ws, row, values, alt=False):
        for col, val in enumerate(values, 1):
            c = ws.cell(row=row, column=col, value=val)
            c.font = CellFont; c.alignment = LeftAlign; c.border = ThinBorder
            if alt: c.fill = AltFill

    def autoWidth(ws, minWidth=10, maxWidth=60):
        for col in ws.columns:
            maxLen = 0
            colLetter = None
            for cell in col:
                if cell.value:
                    maxLen = max(maxLen, len(str(cell.value)))
                    colLetter = cell.column_letter
            if colLetter:
                ws.column_dimensions[colLetter].width = min(max(maxLen + 2, minWidth), maxWidth)

    wb = openpyxl.Workbook()

    # ================================================================
    # Sheet 1: 关键信息总览 (Summary) + 配置校验与风险预警
    # ================================================================
    ws1 = wb.active
    ws1.title = "1-总览"
    # 总览表扩展为 6 列 A-F
    ws1.merge_cells("A1:F1")
    tc = ws1["A1"]
    tc.value = "AURIX TC3xx UCB 关键信息总览与安全校验"
    tc.font = TitleFont; tc.fill = TitleFill; tc.alignment = CenterAlign
    ws1.row_dimensions[1].height = 30

    # 1. 关键信息总览表 (A-B填配置与值，C-F合并为备注)
    applyHeader(ws1, ["配置项", "当前值", "备注", "", "", ""], 2)
    ws1.merge_cells("C2:F2")
    row = 3
    for s in summary:
        applyRow(ws1, row, [s["item"], s["value"], s["note"], "", "", ""], alt=(row % 2 == 0))
        ws1.merge_cells(f"C{row}:F{row}")
        row += 1

    # 2. UCB 区块烧写状态一览 (A-B-C-D 正常，E-F 合并为确认状态)
    row += 1
    ws1.merge_cells(f"A{row}:F{row}")
    sc = ws1.cell(row=row, column=1, value="UCB 区块烧写状态一览")
    sc.font = BoldFont; sc.fill = SectionFill; sc.alignment = CenterAlign
    row += 1
    applyHeader(ws1, ["区块编号", "地址", "功能描述", "类别", "确认状态", ""], row)
    ws1.merge_cells(f"E{row}:F{row}")
    row += 1
    for ov in data["overview"]:
        applyRow(ws1, row, [ov["block_id"], ov["address"], ov["description"], ov["short_name"], "", ""], alt=(row % 2 == 0))
        ws1.merge_cells(f"E{row}:F{row}")
        ws1.cell(row=row, column=5, value=ov["conf_state"]).font = CellFont
        ws1.cell(row=row, column=5).alignment = LeftAlign
        ws1.cell(row=row, column=5).border = ThinBorder
        ws1.cell(row=row, column=6).border = ThinBorder
        row += 1

    # 3. 校验结果与风险预警直接合并进首张 Sheet (A-F 列)
    row += 1
    ws1.merge_cells(f"A{row}:F{row}")
    vc = ws1.cell(row=row, column=1, value="UCB 配置校验与风险预警")
    vc.font = BoldFont; vc.fill = SectionFill; vc.alignment = CenterAlign
    row += 1
    applyHeader(ws1, ["严重级别", "校验类别", "区块", "校验项", "结果", "详细说明"], row)
    row += 1
    for chk in checks:
        vals = [chk["severity"], chk["category"], chk["block"], chk["item"], chk["result"], chk["detail"]]
        applyRow(ws1, row, vals, alt=(row % 2 == 0))
        # 对严重级别单元格做高颜值着色
        sevCell = ws1.cell(row=row, column=1)
        if chk["severity"] == "PASS":
            sevCell.font = PassFont; sevCell.fill = PassFill
        elif chk["severity"] == "WARN":
            sevCell.font = WarnFont; sevCell.fill = WarnFill
        elif chk["severity"] in ("ERROR", "CRITICAL"):
            sevCell.font = CritFont; sevCell.fill = CritFill
        elif chk["severity"] == "INFO":
            sevCell.font = Font(name="Segoe UI", size=10, color="0066CC")
        row += 1

    autoWidth(ws1, minWidth=12, maxWidth=80)

    # ================================================================
    # Sheet 2+: 按 UCB 类别分 Sheet (BMHD / HSMCFG / HSM / HSMCOTP / SWAP / OTP / 通用)
    # ================================================================
    sheetIdx = 2

    # --- BMHD Sheet ---
    if data["bmhd"]:
        ws = wb.create_sheet(f"{sheetIdx}-BMHD引导模式头")
        sheetIdx += 1
        ws.merge_cells("A1:V1")
        ws["A1"].value = "BMHD 引导模式头深度解析 (UCB00-03 ORIG / UCB08-11 COPY)"
        ws["A1"].font = TitleFont; ws["A1"].fill = TitleFill; ws["A1"].alignment = CenterAlign
        ws.row_dimensions[1].height = 30
        headers = ["标签", "区块", "角色", "BMI_BMHDID", "BMHDID", "BMHDID校验", "BMI",
                   "STAD启动地址", "CRC(存储)", "CRC_N(存储)", "CRC(计算)", "CRC校验",
                   "确认码", "确认状态", "PINDIS", "HWCFG启动模式",
                   "CPU0锁步", "CPU1锁步", "CPU2锁步", "CPU3锁步", "LBIST", "CHSW"]
        applyHeader(ws, headers, 2)
        row = 3
        for bmhd in data["bmhd"]:
            role = "ORIGINAL" if bmhd["block_idx"] < 8 else "COPY"
            label = f"BMHD{bmhd['block_idx'] % 8}"
            vals = [label, f"UCB{bmhd['block_idx']:02d}", role, bmhd["bmi_bmhdid"],
                    bmhd["bmhdid"], "OK ✅" if bmhd["bmhdid_ok"] else "FAIL ❌",
                    bmhd["bmi"], bmhd["stad"], bmhd["crc_stored"], bmhd["crc_n_stored"],
                    bmhd["crc_calc"], "PASS ✅" if bmhd["crc_ok"] else "FAIL ❌",
                    bmhd["conf_code"], bmhd["conf_state"], bmhd["pindis"], bmhd["hwcfg"],
                    bmhd["lsena"][0], bmhd["lsena"][1], bmhd["lsena"][2], bmhd["lsena"][3],
                    bmhd["lbistena"], bmhd["chswena"]]
            applyRow(ws, row, vals, alt=(row % 2 == 0))
            # CRC校验着色
            crcCell = ws.cell(row=row, column=12)
            crcCell.font = PassFont if bmhd["crc_ok"] else FailFont
            crcCell.fill = PassFill if bmhd["crc_ok"] else FailFill
            # BMHDID校验着色
            bidCell = ws.cell(row=row, column=6)
            bidCell.font = PassFont if bmhd["bmhdid_ok"] else FailFont
            bidCell.fill = PassFill if bmhd["bmhdid_ok"] else FailFill
            row += 1
            # 密码区 (如果有)
            if bmhd["has_password"] and any(pw != "0x00000000" and pw != "N/A" for pw in bmhd["passwords"]):
                ws.merge_cells(f"A{row}:V{row}")
                pwCell = ws.cell(row=row, column=1, value=f"  密码区: {' | '.join(bmhd['passwords'])}")
                pwCell.font = Font(name="Consolas", size=9, color="666666")
                pwCell.alignment = LeftAlign
                row += 1
        autoWidth(ws)

    # --- HSMCFG Sheet ---
    if data["hsmcfg"]:
        ws = wb.create_sheet(f"{sheetIdx}-HSM引导配置")
        sheetIdx += 1
        ws.merge_cells("A1:F1")
        ws["A1"].value = "HSM 安全模块引导配置 (UCB07 - UCB_HSMCFG)"
        ws["A1"].font = TitleFont; ws["A1"].fill = TitleFill; ws["A1"].alignment = CenterAlign
        ws.row_dimensions[1].height = 30
        applyHeader(ws, ["区块", "寄存器值", "HSMBOOTEN", "SSWWAIT", "HSMDX", "BLKFLAN"], 2)
        row = 3
        for hc in data["hsmcfg"]:
            applyRow(ws, row, [hc["block_name"], hc["proconhsmcfg"], hc["hsmbooten"],
                               hc["sswwait"], hc["hsmdx"], hc["blkflan"]], alt=(row % 2 == 0))
            row += 1
        # 添加说明
        row += 1
        ws.merge_cells(f"A{row}:F{row}")
        noteCell = ws.cell(row=row, column=1,
                           value="说明: HSMBOOTEN控制HSM安全核心是否引导启动; SSWWAIT控制主核是否等待HSM释放; "
                                 "HSMDX控制DFLASH1是否被HSM独占; BLKFLAN控制Flash分析功能是否被禁止。")
        noteCell.font = Font(name="Segoe UI", size=9, italic=True, color="666666")
        noteCell.alignment = LeftAlign
        autoWidth(ws)

    # --- HSM Sheet ---
    if data["hsm"]:
        ws = wb.create_sheet(f"{sheetIdx}-HSM保护配置")
        sheetIdx += 1
        ws.merge_cells("A1:G1")
        ws["A1"].value = "HSM 保护配置 (UCB19 ORIG / UCB27 COPY - PROCONHSM/CBS/CX0/CX1)"
        ws["A1"].font = TitleFont; ws["A1"].fill = TitleFill; ws["A1"].alignment = CenterAlign
        ws.row_dimensions[1].height = 30
        applyHeader(ws, ["区块", "PROCONHSM", "PROCONHSMCBS", "PROCONHSMCX0", "PROCONHSMCX1", "确认码", "确认状态"], 2)
        row = 3
        for hs in data["hsm"]:
            applyRow(ws, row, [hs["block_name"], hs["proconhsm"], hs["proconhsmcbs"],
                               hs["proconhsmcx0"], hs["proconhsmcx1"], hs["conf_code"], hs["conf_state"]],
                     alt=(row % 2 == 0))
            row += 1
        autoWidth(ws)

    # --- HSMCOTP Sheet ---
    if data["hsmcotp"]:
        ws = wb.create_sheet(f"{sheetIdx}-HSM-OTP保护")
        sheetIdx += 1
        ws.merge_cells("A1:K1")
        ws["A1"].value = "HSM OTP 保护配置 (UCB20/21 ORIG / UCB28/29 COPY)"
        ws["A1"].font = TitleFont; ws["A1"].fill = TitleFill; ws["A1"].alignment = CenterAlign
        ws.row_dimensions[1].height = 30
        applyHeader(ws, ["区块", "PROCONUSR", "PROCONHSMCBS", "PROCONHSMCX0", "PROCONHSMCX1",
                         "PROCONHSMCOTP0", "PROCONHSMCOTP1", "PROCONHSMCFG",
                         "HSMBOOTEN", "SSWWAIT", "HSMDX"], 2)
        row = 3
        for hc in data["hsmcotp"]:
            applyRow(ws, row, [hc["block_name"], hc["proconusr"], hc["proconhsmcbs"],
                               hc["proconhsmcx0"], hc["proconhsmcx1"], hc["proconhsmcotp0"],
                               hc["proconhsmcotp1"], hc["proconhsmcfg"],
                               hc["hsmbooten"], hc["sswwait"], hc["hsmdx"]], alt=(row % 2 == 0))
            row += 1
        row += 1
        ws.merge_cells(f"A{row}:K{row}")
        noteCell = ws.cell(row=row, column=1,
                           value="说明: UCB20/28 中的 PROCONHSMCFG 与 UCB07 含义相同(HSMBOOTEN/SSWWAIT/HSMDX/BLKFLAN)。"
                                 "UCB20/28 还包含 PROCONUSR/HSMCBS/HSMCX0/HSMCX1/HSMCOTP0/HSMCOTP1 等 HSM 代码保护配置。")
        noteCell.font = Font(name="Segoe UI", size=9, italic=True, color="666666")
        noteCell.alignment = LeftAlign
        autoWidth(ws)

    # --- SWAP Sheet ---
    if data["swap"]:
        ws = wb.create_sheet(f"{sheetIdx}-SOTA双区切换")
        sheetIdx += 1
        ws.merge_cells("A1:G1")
        ws["A1"].value = "SOTA (在线升级双区 A/B) 交换状态解析 (UCB23 ORIG / UCB31 COPY)"
        ws["A1"].font = TitleFont; ws["A1"].fill = TitleFill; ws["A1"].alignment = CenterAlign
        ws.row_dimensions[1].height = 30
        row = 2
        for sw in data["swap"]:
            ws.merge_cells(f"A{row}:G{row}")
            c = ws.cell(row=row, column=1,
                        value=f"{sw['block_name']}  |  确认状态: {sw['conf_state']}  |  最终判决: {sw['final_region']} ({sw['final_map']})")
            c.font = BoldFont; c.fill = SectionFill; c.alignment = CenterAlign
            row += 1
            applyHeader(ws, ["条目", "MARKERL", "MARKERH (ADDR)", "CONFIRMATIONL", "CONFIRMATIONH", "映射模式", "确认状态"], row)
            row += 1
            if sw["entries"]:
                for entry in sw["entries"]:
                    applyRow(ws, row, [f"Entry {entry['index']:02d}", entry["markerL"], entry["markerH"],
                                       entry["confL"], entry["confH"], entry["mode"], entry["confL_state"]],
                             alt=(row % 2 == 0))
                    row += 1
            else:
                ws.cell(row=row, column=1, value="无有效烧写的 SWAP Entry").font = CellFont
                row += 1
            row += 1
        autoWidth(ws)

    # --- OTP Sheet ---
    if data["otp"]:
        ws = wb.create_sheet(f"{sheetIdx}-OTP保护与PROCONTP")
        sheetIdx += 1
        ws.merge_cells("A1:E1")
        ws["A1"].value = "PFlash OTP/WOP 保护 & PROCONTP 调谐保护 (UCB32-47)"
        ws["A1"].font = TitleFont; ws["A1"].fill = TitleFill; ws["A1"].alignment = CenterAlign
        ws.row_dimensions[1].height = 30
        row = 2
        for otp in data["otp"]:
            ws.merge_cells(f"A{row}:E{row}")
            c = ws.cell(row=row, column=1,
                        value=f"{otp['block_name']} (OTP{otp['otp_index']}_{otp['role']})  |  确认状态: {otp['conf_state']}")
            c.font = BoldFont; c.fill = SectionFill; c.alignment = CenterAlign
            row += 1
            # PROCONTP
            if otp.get("procon_tp"):
                tp = otp["procon_tp"]
                ws.merge_cells(f"A{row}:E{row}")
                tpCell = ws.cell(row=row, column=1,
                                 value=f"PROCONTP: {tp['value']}  |  SWAPEN: {tp['swapen']}  |  BML: {tp['bml']}  |  TP: {tp['tp']}")
                tpCell.font = Font(name="Segoe UI", size=10, bold=True, color="CC0000")
                tpCell.alignment = CenterAlign
                row += 1
                # CPU DDIS
                for i, ddis in enumerate(tp["cpu_ddis"]):
                    applyRow(ws, row, [f"CPU{i} DDIS (LPB访问)", f"[{18+i}]", tp["value"], ddis, ""], alt=(row % 2 == 0))
                    row += 1
            # PROCONOTP
            ws.merge_cells(f"A{row}:E{row}")
            ws.cell(row=row, column=1, value="PROCONOTP (一次性 OTP 保护)").font = CellFont
            row += 1
            applyHeader(ws, ["PFlash Bank", "扇区范围", "寄存器值", "是否激活", ""], row)
            row += 1
            for prot in otp["otp_protections"]:
                activeStr = "是 (已配置)" if prot["active"] else "否 (未配置)"
                applyRow(ws, row, [prot["bank"], prot["sectors"], prot["value"], activeStr, ""], alt=(row % 2 == 0))
                row += 1
            # PROCONWOP
            ws.merge_cells(f"A{row}:E{row}")
            ws.cell(row=row, column=1, value="PROCONWOP (写一次 WOP 保护)").font = CellFont
            row += 1
            applyHeader(ws, ["PFlash Bank", "扇区范围", "寄存器值", "是否激活", ""], row)
            row += 1
            for prot in otp["wop_protections"]:
                activeStr = "是 (已配置)" if prot["active"] else "否 (未配置)"
                applyRow(ws, row, [prot["bank"], prot["sectors"], prot["value"], activeStr, ""], alt=(row % 2 == 0))
                row += 1
            row += 1
        autoWidth(ws)

    # --- 通用区块 Sheets (PFLASH / DFLASH / DBG / ECPRIO / REDSEC / SSW / USER / TEST / RETEST) ---
    for cat, blocks in data["generic"].items():
        if not blocks:
            continue
        ws = wb.create_sheet(f"{sheetIdx}-{cat}")
        sheetIdx += 1
        ws.merge_cells("A1:D1")
        ws["A1"].value = f"{cat} 区块解析"
        ws["A1"].font = TitleFont; ws["A1"].fill = TitleFill; ws["A1"].alignment = CenterAlign
        ws.row_dimensions[1].height = 30
        row = 2
        for blk in blocks:
            ws.merge_cells(f"A{row}:D{row}")
            c = ws.cell(row=row, column=1,
                        value=f"{blk['block_name']} (UCB{blk['block_idx']:02d})  |  确认状态: {blk['conf_state']}")
            c.font = BoldFont; c.fill = SectionFill; c.alignment = CenterAlign
            row += 1
            applyHeader(ws, ["寄存器名", "偏移量", "寄存器值", "描述"], row)
            row += 1
            for field in blk["fields"]:
                applyRow(ws, row, [field["name"], field["offset"], field["value"], field["desc"]],
                         alt=(row % 2 == 0))
                row += 1
            row += 1
        autoWidth(ws)

    # 保存
    outDir = os.path.dirname(outputPath)
    if outDir and not os.path.exists(outDir):
        os.makedirs(outDir, exist_ok=True)
    wb.save(outputPath)


# =====================================================================
# Markdown 报表生成器 (Markdown Report Generator)
# =====================================================================
def generateMarkdownReport(data, checks, summary):
    """从结构化数据生成 Markdown 报告。"""
    lines = ["# AURIX TC3xx UCB 安全与启动配置分析报告", ""]

    # 总览
    lines.append("## 一、关键信息总览")
    lines.append("| 配置项 | 当前值 | 备注 |")
    lines.append("| :--- | :--- | :--- |")
    for s in summary:
        lines.append(f"| {s['item']} | {s['value']} | {s['note']} |")
    lines.append("")

    lines.append("### UCB 区块烧写状态一览")
    lines.append("| 区块 | 地址 | 功能 | 确认状态 |")
    lines.append("| :--- | :--- | :--- | :--- |")
    for ov in data["overview"]:
        lines.append(f"| {ov['block_id']} | {ov['address']} | {ov['short_name']} | {ov['conf_state']} |")
    lines.append("")

    # BMHD
    if data["bmhd"]:
        lines.append("## 二、BMHD 引导模式头解析")
        lines.append("| 标签 | 区块 | BMI | STAD | CRC校验 | BMHDID | PINDIS | HWCFG | CPU0锁步 | LBIST | CHSW |")
        lines.append("| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |")
        for b in data["bmhd"]:
            lines.append(f"| BMHD{b['block_idx']%8} | UCB{b['block_idx']:02d} | `{b['bmi']}` | `{b['stad']}` | "
                         f"{'✅PASS' if b['crc_ok'] else '❌FAIL'} | {'✅' if b['bmhdid_ok'] else '❌'} | "
                         f"{b['pindis']} | {b['hwcfg']} | {b['lsena'][0]} | {b['lbistena']} | {b['chswena']} |")
        lines.append("")

    # HSM
    if data["hsmcfg"]:
        lines.append("## 三、HSM 安全模块引导配置 (UCB07)")
        for hc in data["hsmcfg"]:
            lines.append(f"- **PROCONHSMCFG**: `{hc['proconhsmcfg']}`")
            lines.append(f"  - **HSMBOOTEN**: {hc['hsmbooten']}")
            lines.append(f"  - **SSWWAIT**: {hc['sswwait']}")
            lines.append(f"  - **HSMDX**: {hc['hsmdx']}")
            lines.append(f"  - **BLKFLAN**: {hc['blkflan']}")
        lines.append("")
    if data["hsmcotp"]:
        lines.append("### HSM OTP 保护配置 (UCB20/21/28/29)")
        lines.append("| 区块 | HSMBOOTEN | SSWWAIT | HSMDX | PROCONHSMCFG |")
        lines.append("| :--- | :--- | :--- | :--- | :--- |")
        for hc in data["hsmcotp"]:
            lines.append(f"| {hc['block_name']} | {hc['hsmbooten']} | {hc['sswwait']} | {hc['hsmdx']} | `{hc['proconhsmcfg']}` |")
        lines.append("")

    # SWAP
    if data["swap"]:
        lines.append("## 四、SOTA 双区切换分析")
        for sw in data["swap"]:
            lines.append(f"### {sw['block_name']}")
            lines.append(f"- **最终判决**: {sw['final_region']} ({sw['final_map']})")
            if sw["entries"]:
                lines.append("| 条目 | MARKERL | MARKERH | CONFIRMATIONL | 模式 | 确认状态 |")
                lines.append("| :--- | :--- | :--- | :--- | :--- | :--- |")
                for e in sw["entries"]:
                    lines.append(f"| Entry {e['index']:02d} | `{e['markerL']}` | `{e['markerH']}` | `{e['confL']}` | {e['mode']} | {e['confL_state']} |")
        lines.append("")

    # OTP
    if data["otp"]:
        lines.append("## 五、OTP 保护与 PROCONTP 调谐保护")
        for otp in data["otp"]:
            lines.append(f"### {otp['block_name']} (OTP{otp['otp_index']}_{otp['role']})")
            if otp.get("procon_tp"):
                tp = otp["procon_tp"]
                lines.append(f"- **PROCONTP**: `{tp['value']}` → SWAPEN: {tp['swapen']} | BML: {tp['bml']} | TP: {tp['tp']}")
            lines.append("")
        lines.append("")

    # 校验结果
    lines.append("## 六、校验结果与风险预警")
    lines.append("| 级别 | 类别 | 区块 | 校验项 | 结果 | 说明 |")
    lines.append("| :--- | :--- | :--- | :--- | :--- | :--- |")
    for chk in checks:
        lines.append(f"| {chk['severity']} | {chk['category']} | {chk['block']} | {chk['item']} | {chk['result']} | {chk['detail'][:80]} |")

    return "\n".join(lines)


# =====================================================================
# 程序主入口 (Main Entry Point)
# =====================================================================
def main():
    # 修复 Windows 控制台中文编码问题
    if sys.platform == "win32":
        try:
            sys.stdout.reconfigure(encoding="utf-8")
            sys.stderr.reconfigure(encoding="utf-8")
        except Exception:
            pass

    if len(sys.argv) < 2:
        print("Usage: python aurix_hex_analyzer.py <hex_or_srec_file_path> [output_report_path]")
        print("  output_report_path: .xlsx for Excel, .md for Markdown")
        print("  若不指定输出路径，自动生成: <输入文件名>_UCB_Analysis_<时间戳>.xlsx")
        sys.exit(1)

    inputFile = sys.argv[1]
    if not os.path.exists(inputFile):
        print(f"Error: File '{inputFile}' does not exist.")
        sys.exit(1)

    # 自动生成输出文件名
    if len(sys.argv) > 2:
        outputFile = sys.argv[2]
    else:
        from datetime import datetime
        inputBaseName = os.path.splitext(os.path.basename(inputFile))[0]
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        # 去掉默认的 .xlsx 后缀，从而默认进入 else 分支同时生成 Excel 和 Markdown 两种格式
        outputFile = f"tmp/{inputBaseName}_UCB_Analysis_{timestamp}"

    print(f"Parsing hex/srec file: {inputFile} ...")
    memory = loadHexOrSrec(inputFile)
    print(f"Successfully loaded {len(memory)} bytes.")

    # 结构化分析
    data = analyzeAllUcbs(memory)
    print(f"Analysis done: {len(data['overview'])} UCB blocks populated.")

    # 校验引擎
    checks = runValidationChecks(data, memory)
    criticalCount = sum(1 for c in checks if c["severity"] == "CRITICAL")
    errorCount = sum(1 for c in checks if c["severity"] == "ERROR")
    warnCount = sum(1 for c in checks if c["severity"] == "WARN")
    print(f"Validation: {len(checks)} checks done. CRITICAL={criticalCount}, ERROR={errorCount}, WARN={warnCount}")

    # 关键信息摘要
    summary = extractSummary(data, checks)

    # 确保输出目录存在
    outDir = os.path.dirname(outputFile)
    if outDir and not os.path.exists(outDir):
        os.makedirs(outDir, exist_ok=True)

    # 根据扩展名选择输出格式
    ext = os.path.splitext(outputFile)[1].lower()
    if ext == ".xlsx":
        generateExcelReport(data, checks, summary, outputFile)
        print(f"Excel report saved to: {outputFile}")
    elif ext == ".md":
        mdContent = generateMarkdownReport(data, checks, summary)
        with open(outputFile, "w", encoding="utf-8") as f:
            f.write(mdContent)
        print(f"Markdown report saved to: {outputFile}")
    else:
        xlsxPath = os.path.splitext(outputFile)[0] + ".xlsx"
        mdPath = os.path.splitext(outputFile)[0] + ".md"
        generateExcelReport(data, checks, summary, xlsxPath)
        mdContent = generateMarkdownReport(data, checks, summary)
        with open(mdPath, "w", encoding="utf-8") as f:
            f.write(mdContent)
        print(f"Excel report saved to: {xlsxPath}")
        print(f"Markdown report saved to: {mdPath}")

    # 控制台输出关键校验结果
    if criticalCount > 0:
        print("\n⚠️  CRITICAL WARNINGS:")
        for c in checks:
            if c["severity"] == "CRITICAL":
                print(f"  [{c['block']}] {c['item']}: {c['detail'][:120]}")

if __name__ == "__main__":
    main()
