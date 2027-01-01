@echo off
chcp 65001 >nul
setlocal
title Agent 测试版 安装 / 升级

set "ROOT=%~dp0"
if "%ROOT:~-1%"=="\" set "ROOT=%ROOT:~0,-1%"
set "PS1=%ROOT%\scripts\install.ps1"
if not exist "%PS1%" (
  echo 未找到安装脚本：%PS1%
  echo 请先完整解压压缩包，再运行本文件。
  pause
  exit /b 1
)

rem 双击（不带参数）：打开图形安装向导，隐藏黑色命令行窗口
if "%~1"=="" (
  start "" powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "%PS1%"
  exit /b 0
)

rem 带参数：按命令行方式运行（例如 一键安装.bat -NoUi -NoStart -InstallDir "某路径"）
set "ARGS=%*"
set "ARGS=%ARGS:--no-start=-NoStart%"
set "ARGS=%ARGS:--no-ui=-NoUi%"
set "ARGS=%ARGS:--no-shortcuts=-NoShortcuts%"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%PS1%" %ARGS%
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
  echo.
  echo 安装未完成，请查看上面的提示。
  pause
)
exit /b %RC%
