# 最先加载 .env(代理等环境变量), 必须在任何业务 import 之前,
# 确保子进程(UI/Agent)通过 fork 继承到代理设置。
from Common.env_loader import load_dotenv
load_dotenv()

import json
from datetime import datetime
from pathlib import Path
from time import sleep


import multiprocessing as mp
from UI.Display import UI_display
from UI.boot_animation import boot_animation   # 启动动画：V4.png 直接转终端位图
from Agent.Agent_main import Agent_Task_Background


def main():
    print(f"\n{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}  [INFO] 进入Octopus main函数")
    boot_animation()  # 先播启动动画，独占终端播完再拉起子进程，避免 and 子进程的输出抢屏
    UI_conn, Agent_conn = mp.Pipe()
    # Windows 下 mp.Process 不支持 cwd=，子进程默认继承父进程 cwd；
    # start.bat 已 cd /d 到项目根，因此 Path("config")/... 相对路径一定能命中。
    p = mp.Process(target=UI_display, args=(UI_conn,))
    sleep(0.5)  # 确保UI进程先启动，避免Agent进程抢占终端输出
    p2 = mp.Process(target=Agent_Task_Background, args=(Agent_conn,))
    p.start()
    p2.start()

    # 等待子进程退出：UI 进程收到 Ctrl+C 后会发 ExitRequest 让 Agent 进程自行退出，
    # 因此正常情况下两个 join 都会返回。加超时 + 兜底 terminate()，防止某一方卡死导致
    # 主进程被 join 永久阻塞（这正是之前需要按两次 Ctrl+C 的原因：第二次是打断 join）。
    try:
        p.join()
        p2.join(timeout=0.5)
    except KeyboardInterrupt:
        # 用户连按 Ctrl+C：强制收尾
        pass
    finally:
        if p.is_alive():
            p.terminate()
        if p2.is_alive():
            p2.terminate()




if __name__ == "__main__":  # Windows下必须要有这个保护
    main()
 