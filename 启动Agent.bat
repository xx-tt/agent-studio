@echo off
chcp 65001 >nul
setlocal
set "ROOT=%~dp0"
if "%ROOT:~-1%"=="\" set "ROOT=%ROOT:~0,-1%"
set "EXE=%ROOT%\desktop\node_modules\electron\dist\electron.exe"
if not exist "%EXE%" (
  echo 未找到 Electron，请先双击运行「一键安装.bat」。
  pause
  exit /b 1
)
set "ELECTRON_RUN_AS_NODE="
start "" "%EXE%" "%ROOT%\desktop"
exit /b 0
