@echo off
chcp 65001 >nul
setlocal EnableExtensions
title Agent 测试版 一键安装

set "SRC=%~dp0"
if "%SRC:~-1%"=="\" set "SRC=%SRC:~0,-1%"
rem 安装目录：有 D 盘时装到 D:\AgentTest（与说明一致）；没有 D 盘时就在解压目录就地安装
if exist D:\ (set "TARGET=D:\AgentTest") else (set "TARGET=%SRC%")
set "NO_START="
if /I "%~1"=="--no-start" set "NO_START=1"

echo ==========================================
echo   Agent 测试版 - 一键安装
echo ==========================================
echo   安装目录：%TARGET%
echo.

if /I not "%SRC%"=="%TARGET%" (
  echo [1/5] 复制文件到 %TARGET% ...
  robocopy "%SRC%" "%TARGET%" /E /XD node_modules .venv data downloads releases electron-data /NFL /NDL /NJH /NJS /NP >nul
  if errorlevel 8 (
    echo [x] 复制失败：请检查磁盘空间、权限，或先关闭正在运行的 Agent。
    if not defined NO_START pause
    exit /b 1
  )
) else (
  echo [1/5] 已在 %TARGET% 中，跳过复制。
)
set "ROOT=%TARGET%"
for %%D in (data downloads releases) do if not exist "%ROOT%\%%D" mkdir "%ROOT%\%%D"

echo [2/5] 检查 Python 依赖 ...
set "PY=%ROOT%\backend\.venv\Scripts\python.exe"
if not exist "%PY%" (
  where py >nul 2>nul
  if not errorlevel 1 (
    py -3 -m venv "%ROOT%\backend\.venv"
  ) else (
    where python >nul 2>nul
    if not errorlevel 1 (
      python -m venv "%ROOT%\backend\.venv"
    )
  )
)
if not exist "%PY%" (
  echo [x] 未找到可用的 Python 3，请先安装 Python 3.10 - 3.13 并勾选 "Add python.exe to PATH"。
  echo     下载：https://www.python.org/downloads/windows/
  if not defined NO_START pause
  exit /b 1
)
"%PY%" -c "import importlib.util as u;mods=['fastapi','uvicorn','sqlalchemy','aiosqlite','pydantic_settings','httpx','multipart','cryptography','langchain_core','langchain_openai','langgraph','bs4','pptx','docx','openpyxl','reportlab','PIL','matplotlib','playwright','pypdf','pandas','numpy'];miss=[m for m in mods if u.find_spec(m) is None];print(','.join(miss) if miss else 'OK')" > "%TEMP%\agent_dep_check.txt" 2>nul
set "MISSING="
if exist "%TEMP%\agent_dep_check.txt" set /p MISSING=<"%TEMP%\agent_dep_check.txt"
if exist "%TEMP%\agent_dep_check.txt" del /q "%TEMP%\agent_dep_check.txt" >nul 2>nul
if /I not "%MISSING%"=="OK" (
  if defined MISSING echo       缺少运行依赖：%MISSING%
  echo       正在安装 Python 依赖（约 300 MB，首次需几分钟）...
  "%PY%" -m pip install -r "%ROOT%\backend\requirements.txt" -q
  if errorlevel 1 (
    echo       默认源失败，改用清华镜像重试 ...
    "%PY%" -m pip install -r "%ROOT%\backend\requirements.txt" -q -i https://pypi.tuna.tsinghua.edu.cn/simple
    if errorlevel 1 (
      echo [x] Python 依赖安装失败，请检查网络后重试。
      if not defined NO_START pause
      exit /b 1
    )
  )
) else (
  echo       Python 依赖已就绪。
)

set "EM_SAVED=%ELECTRON_MIRROR%"
echo [3/5] 检查桌面端与前端 ...
set "EXE=%ROOT%\desktop\node_modules\electron\dist\electron.exe"
if not exist "%EXE%" (
  where npm >nul 2>nul
  if errorlevel 1 (
    echo [x] 未找到 npm / Node.js，无法安装 Electron，请先安装 Node.js 18+（https://nodejs.org）。
    if not defined NO_START pause
    exit /b 1
  )
  echo       正在安装 Electron（约 270 MB），请稍候 ...
  pushd "%ROOT%\desktop"
  rem 国内直连 GitHub 下载 Electron 经常卡住，默认走 npmmirror 镜像（已手动设过 ELECTRON_MIRROR 则按你的来）
  if not defined ELECTRON_MIRROR set "ELECTRON_MIRROR=https://npmmirror.com/mirrors/electron/"
  call npm install --no-audit --no-fund
  if not exist "%ROOT%\desktop\node_modules\electron\dist\electron.exe" (
    echo       镜像没拿到 Electron，改用官方源重试 ...
    set "ELECTRON_MIRROR=%EM_SAVED%"
    call npm install --no-audit --no-fund
  )
  popd
)
if not exist "%ROOT%\frontend\dist\index.html" (
  where npm >nul 2>nul
  if errorlevel 1 (
    echo [x] 未找到 npm / Node.js，无法构建前端。
    if not defined NO_START pause
    exit /b 1
  )
  echo       正在构建前端 ...
  pushd "%ROOT%\frontend"
  call npm install --no-audit --no-fund
  call npm run build
  popd
)
if not exist "%EXE%" (
  echo [x] Electron 安装失败：%EXE%
  echo     请检查网络（或手动设置环境变量 ELECTRON_MIRROR 后重试）。
  if not defined NO_START pause
  exit /b 1
)
echo       桌面端与前端已就绪。

if not exist "%ROOT%\data\app.db" (
  if exist "%APPDATA%\agent-studio\data\app.db" (
    echo       发现旧版数据，迁移到 %ROOT%\data ...
    robocopy "%APPDATA%\agent-studio\data" "%ROOT%\data" /E /NFL /NDL /NJH /NJS /NP >nul
  )
)

echo [4/5] 创建快捷方式 ...
powershell -NoProfile -ExecutionPolicy Bypass -File "%ROOT%\scripts\make-shortcuts.ps1" -Root "%ROOT%"

if defined NO_START (
  echo [5/5] 已跳过启动（--no-start）。
  echo.
  echo 安装完成：%ROOT%
  exit /b 0
)

echo [5/5] 启动 Agent 测试版 ...
set "ELECTRON_RUN_AS_NODE="
start "" "%EXE%" "%ROOT%\desktop"
echo.
echo 安装完成。桌面与开始菜单已创建「Agent 测试版」快捷方式。
echo 数据、下载、发布包都在 %ROOT% 内：data / downloads / releases
exit /b 0
