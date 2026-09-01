@echo off
REM ============================================================
REM Octopus local starter (double-click to run)
REM Usage: double-click start.bat in the project root,
REM        or run ".\start.bat" from PowerShell / cmd.
REM Steps: switch to script dir -> capture caller cwd ->
REM        activate .venv (if exists) -> launch main.py
REM ============================================================
setlocal
chcp 65001 >nul
title Octopus - Start

REM Switch to the script's directory so relative paths
REM (.venv, main.py, log) are always resolved correctly.
cd /d "%~dp0"

REM Capture the caller's current working directory so the LLM
REM can see where the user actually invoked Octopus from.
set "OCTOPUS_USER_CWD=%CD%"

REM Prefer the venv interpreter; warn if it is missing instead
REM of silently falling back to a broken system Python.
if exist ".venv\Scripts\activate.bat" (
    call ".venv\Scripts\activate.bat" 2>nul
) else (
    echo [WARN] .venv\Scripts\activate.bat not found.
    echo        Please run install.bat first to install dependencies.
    echo        Press any key to continue with system Python...
    pause >nul
)

REM Launch the main program and forward all CLI arguments.
echo [%DATE% %TIME%] Octopus starting via start.bat ...
python main.py %*
set "OCT_EXIT=%errorlevel%"

REM Keep the window open after exit so users can read logs
REM (otherwise a double-click run flashes past too quickly).
echo.
if not "%OCT_EXIT%"=="0" (
    echo [Exit code %OCT_EXIT%] Octopus exited with an error.
) else (
    echo Octopus exited normally.
)
echo Press any key to close this window...
pause >nul
endlocal
