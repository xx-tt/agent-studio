@echo off
chcp 65001 >nul
setlocal
set "ROOT=%~dp0"
if "%ROOT:~-1%"=="\" set "ROOT=%ROOT:~0,-1%"
powershell -NoProfile -ExecutionPolicy Bypass -File "%ROOT%\scripts\package.ps1" -Root "%ROOT%"
echo.
echo 发布包在 %ROOT%\releases 里，可直接下载/拷贝给别人。
if /I not "%~1"=="--no-pause" pause
exit /b 0
