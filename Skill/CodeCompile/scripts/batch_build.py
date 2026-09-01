# -*- coding: utf-8 -*-
"""
TAIJI 18 组 CLEAN + 18 组 BUILD 批量脚本（完整清理重建）
18 组 = 分区(BL/BLU/BM) x 芯片(TC37X/TC38X/TC39X) x 供应商(CUBAS/VECTOR)

执行策略：
  阶段 1：先跑完 18 组 clean（-c 参数）
  阶段 2：再跑完 18 组 build（-o 参数）

使用方法：
  1. 确认 BUILD_DIR / LOG_DIR 路径正确
  2. 后台启动：process_manage start
     command: cd /d {LOG_DIR} && set PYTHONIOENCODING=utf-8 && python batch_build.py > master_batch.log 2>&1
  3. 挂 create_timer(300s) 轮询 result.json

关键设计：
  - CUBAS: CREATE_NEW_CONSOLE + cmd /c 内部重定向（解决 TTY/ANSI 问题）
  - VECTOR: 标准管道捕获
  - PYTHONUNBUFFERED=1: 强制子进程 Python 行缓冲，日志实时落盘
  - 进度实时写入 result.json，供外部轮询
  - clean 日志命名加 CLEAN_ 前缀，避免覆盖 build 日志
"""
import json
import os
import subprocess
import time
from datetime import datetime

# ---- 基本配置（按需修改） ----
BUILD_DIR = r"C:\TAIJI_0807\Config\Autosar\build"
LOG_DIR = r"C:\Users\HYG2SZH\taiji_build_logs"
RESULT_FILE = os.path.join(LOG_DIR, "result.json")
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


def run_step(partition, chip, vendor, action):
    """执行单组 clean/build 步骤
    action: 'clean' → Build.bat -p T1J -c {分区} ...
            'build' → Build.bat -p T1J -o {分区} ...
    返回 (是否成功, 耗时秒)
    """
    flag = "-c" if action == "clean" else "-o"
    build_arg = f"-p T1J {flag} {partition} -tc {chip} -bv {vendor}"

    # 日志命名：clean 加 CLEAN_ 前缀
    if action == "clean":
        log_name = f"T1J_CLEAN_{partition}_{chip}_{vendor}.txt"
    else:
        log_name = f"T1J_{partition}_{chip}_{vendor}.txt"
    log_file = os.path.join(LOG_DIR, log_name)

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
                env=ENV,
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

    elapsed = time.time() - start
    return ok, elapsed


def main():
    os.makedirs(LOG_DIR, exist_ok=True)
    log(f"=== TAIJI 批量任务开始：{N} clean + {N} build = {2*N} 步 ===")

    result = {
        "start_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "end_time": None,
        "status": "running",
        "phase": "clean",
        "total": N,
        "clean_done": 0, "clean_success": 0, "clean_failed": 0,
        "build_done": 0, "build_success": 0, "build_failed": 0,
        "clean_tasks": [],
        "build_tasks": [],
    }
    save_result(result)

    def record(task, phase):
        """把单步结果写入 result 对应数组，并刷新计数与落盘"""
        if phase == "clean":
            result["clean_done"] += 1
            key_cnt = "clean_"
        else:
            result["build_done"] += 1
            key_cnt = "build_"
        if task["status"] == "success":
            result[key_cnt + "success"] += 1
        else:
            result[key_cnt + "failed"] += 1
        result[f"{phase}_tasks"].append(task)
        save_result(result)

    # ---------- 阶段 1：clean ----------
    log("=== [阶段 1/2] CLEAN 开始 ===")
    for idx, (p, tc, bv) in enumerate(COMBOS, start=1):
        key = f"T1J_{p}_{tc}_{bv}"
        log(f"[CLEAN {idx}/{N}] 开始 {key}")
        ok, elapsed = run_step(p, tc, bv, "clean")
        st = "success" if ok else "failed"
        record({
            "id": idx, "key": f"CLEAN_{key}",
            "cmd": f"Build.bat -p T1J -c {p} -tc {tc} -bv {bv}",
            "status": st, "elapsed_sec": round(elapsed, 1),
            "log_file": f"T1J_CLEAN_{p}_{tc}_{bv}.txt",
            "finish_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }, "clean")
        log(f"[CLEAN {idx}/{N}] {key} => {st} ({elapsed:.1f}s)")

    result["phase"] = "build"
    save_result(result)

    # ---------- 阶段 2：build ----------
    log("=== [阶段 2/2] BUILD 开始 ===")
    for idx, (p, tc, bv) in enumerate(COMBOS, start=1):
        key = f"T1J_{p}_{tc}_{bv}"
        log(f"[BUILD {idx}/{N}] 开始 {key}")
        ok, elapsed = run_step(p, tc, bv, "build")
        st = "success" if ok else "failed"
        record({
            "id": idx, "key": key,
            "cmd": f"Build.bat -p T1J -o {p} -tc {tc} -bv {bv}",
            "status": st, "elapsed_sec": round(elapsed, 1),
            "log_file": f"T1J_{p}_{tc}_{bv}.txt",
            "finish_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }, "build")
        log(f"[BUILD {idx}/{N}] {key} => {st} ({elapsed:.1f}s)")

    # ---------- 汇总 ----------
    result["end_time"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    result["phase"] = "finished"
    result["status"] = "finished"
    save_result(result)
    log(
        f"=== 全部完成：CLEAN {result['clean_success']}/{N} OK，"
        f"BUILD {result['build_success']}/{N} OK，"
        f"BUILD 失败 {result['build_failed']} 组 ==="
    )


if __name__ == "__main__":
    main()