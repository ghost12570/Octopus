# -*- coding: utf-8 -*-
"""
TAIJI 18 组 BUILD 批量脚本（纯 build，无 clean 阶段）
18 组 = 分区(BL/BLU/BM) x 芯片(TC37X/TC38X/TC39X) x 供应商(CUBAS/VECTOR)

使用方法：
  1. 确认 BUILD_DIR / LOG_DIR 路径正确
  2. 后台启动：process_manage start
     command: cd /d {LOG_DIR} && set PYTHONIOENCODING=utf-8 && python build_18.py > master_build18.log 2>&1
  3. 挂 create_timer(300s) 轮询 result_build18.json

关键设计：
  - CUBAS: CREATE_NEW_CONSOLE + cmd /c 内部重定向（解决 TTY/ANSI 问题）
  - VECTOR: 标准管道捕获
  - PYTHONUNBUFFERED=1: 强制子进程 Python 行缓冲，日志实时落盘
  - 进度实时写入 result_build18.json，供外部轮询
"""
import json
import os
import subprocess
import time
from datetime import datetime

# ---- 基本配置（按需修改） ----
BUILD_DIR = r"C:\TAIJI_0807\Config\Autosar\build"
LOG_DIR = r"C:\Users\HYG2SZH\taiji_build_logs"
RESULT_FILE = os.path.join(LOG_DIR, "result_build18.json")
TIMEOUT_SEC = 60 * 60  # 单步超时 1 小时

# 18 组 = 3 分区 x 3 芯片 x 2 供应商
PARTITIONS = ["BL", "BLU", "BM"]
CHIPS = ["TC37X", "TC38X", "TC39X"]
VENDORS = ["CUBAS", "VECTOR"]
COMBOS = [(p, tc, bv) for p in PARTITIONS for tc in CHIPS for bv in VENDORS]
N = len(COMBOS)  # 18

# 环境变量：强制所有 Python 子进程行缓冲（日志实时落盘）
ENV = os.environ.copy()
ENV["PYTHONIOENCODING"] = "utf-8"
ENV["PYTHONUNBUFFERED"] = "1"


def log(msg):
    """带时间戳打印日志（stdout 会被外层重定向到 master.log）"""
    print(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {msg}", flush=True)


def save_result(result):
    """原子写入结果文件，避免外部读到半写状态"""
    tmp = RESULT_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    os.replace(tmp, RESULT_FILE)


def run_build(partition, chip, vendor):
    """执行单组 build，返回 (是否成功, 耗时秒)"""
    build_arg = f"-p T1J -o {partition} -tc {chip} -bv {vendor}"
    log_file = os.path.join(LOG_DIR, f"T1J_{partition}_{chip}_{vendor}.txt")

    start = time.time()
    ok = False
    try:
        if vendor == "CUBAS":
            # CUBAS 方案：CREATE_NEW_CONSOLE + cmd /c 内部重定向（已验证）
            full_cmd = (
                f'cmd /c "cd /d {BUILD_DIR} && .\\Build.bat {build_arg} '
                f'> {log_file} 2>&1"'
            )
            proc = subprocess.run(
                full_cmd, shell=True, stdin=subprocess.DEVNULL,
                timeout=TIMEOUT_SEC,
                creationflags=subprocess.CREATE_NEW_CONSOLE,
                env=ENV,  # 传递 PYTHONUNBUFFERED 给子进程
            )
            ok = (proc.returncode == 0)
        else:
            # VECTOR 方案：标准管道捕获
            with open(log_file, "w", encoding="utf-8", errors="replace") as f:
                proc = subprocess.run(
                    f".\\Build.bat {build_arg}",
                    shell=True, stdin=subprocess.DEVNULL,
                    stdout=f, stderr=subprocess.STDOUT,
                    timeout=TIMEOUT_SEC, cwd=BUILD_DIR,
                    env=ENV,
                )
            ok = (proc.returncode == 0)
    except subprocess.TimeoutExpired:
        log(f"  TIMEOUT after {TIMEOUT_SEC}s")
    except Exception as e:
        log(f"  EXCEPTION: {e}")

    return ok, time.time() - start


def main():
    os.makedirs(LOG_DIR, exist_ok=True)
    log(f"=== TAIJI 18 组 BUILD 开始 ===")

    result = {
        "start_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "end_time": None,
        "status": "running",
        "total": N,
        "done": 0, "success": 0, "failed": 0,
        "tasks": [],
    }
    save_result(result)

    for idx, (p, tc, bv) in enumerate(COMBOS, start=1):
        key = f"T1J_{p}_{tc}_{bv}"
        log(f"[{idx}/{N}] 开始 {key}")
        ok, elapsed = run_build(p, tc, bv)
        st = "success" if ok else "failed"
        result["done"] += 1
        if ok:
            result["success"] += 1
        else:
            result["failed"] += 1
        result["tasks"].append({
            "id": idx, "key": key,
            "cmd": f"Build.bat -p T1J -o {p} -tc {tc} -bv {bv}",
            "status": st, "elapsed_sec": round(elapsed, 1),
            "log_file": f"T1J_{p}_{tc}_{bv}.txt",
            "finish_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        })
        save_result(result)
        log(f"[{idx}/{N}] {key} => {st} ({elapsed:.1f}s)")

    result["end_time"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    result["status"] = "finished"
    save_result(result)
    log(f"=== 全部完成：{result['success']}/{N} OK，失败 {result['failed']} 组 ===")


if __name__ == "__main__":
    main()