@echo off
echo [%DATE% %TIME%] Octopus start...
REM ============================================================
REM Octopus 全局启动入口
REM 在 cmd / PowerShell / Win+R 中输入 octopus 即可启动
REM ============================================================
chcp 65001 >nul
title Octopus
REM cd 到安装目录前，先捕获调用者当前目录，作为 LLM 感知的"用户工作目录"
set "OCTOPUS_USER_CWD=%CD%"
cd /d "%~dp0"

REM 激活虚拟环境（静默，不输出激活提示）
call ".venv\Scripts\activate.bat" 2>nul

REM 切换到备用屏幕缓冲区，并清屏 + 光标归位到左上角
@REM python -c "import sys;sys.stdout.write('\x1b[?1049h\x1b[2J\x1b[H')"

REM 启动 Octopus 主程序
cmd /c python main.py %*

REM 程序退出后，切回主屏幕缓冲区（恢复之前的内容）
@REM python -c "import sys;sys.stdout.write('\x1b[?1049l')"