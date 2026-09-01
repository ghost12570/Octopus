@echo off
REM ============================================================
REM Octopus 一键安装脚本（Windows）
REM 用法：双击 install.bat  或  在项目根目录执行 install.bat
REM 做的事：建/复用 .venv → 激活 → pip 装全部依赖 → 装 Chromium → 检测系统依赖
REM ============================================================
setlocal EnableDelayedExpansion
chcp 65001 >nul

cd /d "%~dp0"
echo ============================================================
echo   Octopus 安装脚本
echo   工作目录: %CD%
echo ============================================================

REM ---- 1. 找 Python（优先 py launcher，回退 python）----
set "PY_CMD="
where py >nul 2>nul && set "PY_CMD=py"
if not defined PY_CMD (
    where python >nul 2>nul && set "PY_CMD=python"
)
if not defined PY_CMD (
    echo [错误] 未找到 Python。请先安装 Python 3.10+：https://www.python.org/downloads/
    pause & exit /b 1
)
echo [1/5] 使用 Python: %PY_CMD%
%PY_CMD% --version

REM ---- 2. 创建/复用虚拟环境 .venv ----
if not exist ".venv\Scripts\python.exe" (
    echo [2/5] 创建虚拟环境 .venv ...
    %PY_CMD% -m venv .venv
    if errorlevel 1 (
        echo [错误] 创建虚拟环境失败。
        pause & exit /b 1
    )
) else (
    echo [2/5] 已存在虚拟环境 .venv，复用。
)
set "VENV_PY=.venv\Scripts\python.exe"
set "VENV_PIP=.venv\Scripts\python.exe -m pip"

REM ---- 3. 升级 pip 并安装依赖 ----
echo [3/5] 升级 pip 并安装依赖（requirements.txt）...
%VENV_PIP% install --upgrade pip >nul
%VENV_PIP% install -r requirements.txt
if errorlevel 1 (
    echo [警告] 部分依赖安装失败。可手动重跑：%VENV_PIP% install -r requirements.txt
    echo        装不上的库可整行注释后跳过（不影响 Octopus 启动）。
) else (
    echo [3/5] 依赖安装完成。
)

REM ---- 4. 安装 Chromium 内核（browser_action 需要）----
echo [4/5] 安装 Playwright Chromium 内核（browser_action 需要，约 150MB）...
REM 内网环境下 Playwright 下载内核会因 TLS 拦截失败（UNABLE_TO_GET_ISSUER_CERT_LOCALLY），
REM 需把 Bosch 企业根证书导出为 PEM 喂给其内置 Node。先试直接下载，失败则导出证书重试。
%VENV_PY% -m playwright install chromium
if errorlevel 1 (
    echo [4/5] 直接下载失败（可能是内网 TLS 拦截），尝试导出企业根证书后重试...
    powershell -NoProfile -Command ^
      "$c = Get-ChildItem Cert:\LocalMachine\Root,Cert:\CurrentUser\Root | Where-Object { $_.Subject -match 'Bosch|RB RootCA|RB-CA|RB IssuingCA' } | Sort-Object Thumbprint -Unique;" ^
      "$pem = $c | ForEach-Object { '-----BEGIN CERTIFICATE-----'; [Convert]::ToBase64String($_.RawData,'InsertLineBreaks'); '-----END CERTIFICATE-----' };" ^
      "$pem | Set-Content -Path 'bosch_cacert.pem' -Encoding ASCII;" ^
      "Write-Host ('  导出 ' + $c.Count + ' 个企业根证书 -> bosch_cacert.pem')"
    set "NODE_EXTRA_CA_CERTS=%CD%\bosch_cacert.pem"
    %VENV_PY% -m playwright install chromium
    if errorlevel 1 (
        echo [警告] Chromium 安装失败。browser_action 工具暂不可用。
        echo        可稍后手动执行：%VENV_PY% -m playwright install chromium
        echo        内网环境若报 TLS 错误，参考 install.bat 第 4 步的证书导出逻辑。
    ) else (
        echo [4/5] Chromium 安装完成（通过企业证书）。
    )
) else (
    echo [4/5] Chromium 安装完成。
)

REM ---- 5. 检测系统依赖（非 pip）----
echo [5/5] 检测系统依赖...
set "MISSING_SYS=0"

where pandoc >nul 2>nul && (echo   [OK] Pandoc) || (echo   [缺] Pandoc ^(DocumentConverter 转 Word/PPT 需要^) & set "MISSING_SYS=1")

set "HAS_SOFFICE=0"
where soffice >nul 2>nul && set "HAS_SOFFICE=1"
if not "!HAS_SOFFICE!"=="1" (
    if exist "C:\Program Files\LibreOffice\program\soffice.exe" set "HAS_SOFFICE=1"
)
if "!HAS_SOFFICE!"=="1" (echo   [OK] LibreOffice) else (echo   [缺] LibreOffice ^(DocumentConverter 转 PDF/旧格式需要^) & set "MISSING_SYS=1")

where tesseract >nul 2>nul && (echo   [OK] Tesseract) || (echo   [缺] Tesseract ^(ocr_image 可选，未装则用 rapidocr 后端^))

if "!MISSING_SYS!"=="1" (
    echo.
    echo   缺失的系统依赖可用 winget 安装（管理员 PowerShell）：
    echo     winget install --id JohnMacFarlane.Pandoc
    echo     winget install --id TheDocumentFoundation.LibreOffice
)

REM ---- 完成 ----
echo.
echo ============================================================
echo   安装完成。
echo   启动 Octopus：先激活虚拟环境再运行 main.py
echo     .venv\Scripts\activate
echo     python main.py
echo ============================================================
pause
endlocal