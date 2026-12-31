param(
  [string]$Root = "",
  [switch]$NoDesktop,
  [switch]$NoStartMenu
)
$ErrorActionPreference = "Stop"
if (-not $Root) { $Root = Split-Path -Parent $PSScriptRoot }
$Root = (Resolve-Path -LiteralPath $Root).Path
$exe = Join-Path $Root "desktop\node_modules\electron\dist\electron.exe"
$appDir = Join-Path $Root "desktop"
$icon = Join-Path $Root "desktop\assets\icon.ico"
if (-not (Test-Path -LiteralPath $exe)) {
  Write-Host "[x] 未找到 Electron：$exe，请先运行「一键安装.bat」" -ForegroundColor Red
  exit 1
}
$ws = New-Object -ComObject WScript.Shell
$targets = @()
if (-not $NoDesktop) { $targets += (Join-Path ([Environment]::GetFolderPath('Desktop')) "Agent 测试版.lnk") }
if (-not $NoStartMenu) { $targets += (Join-Path ([Environment]::GetFolderPath('Programs')) "Agent 测试版.lnk") }
$targets += (Join-Path $Root "启动 Agent 测试版.lnk")
foreach ($t in $targets) {
  try {
    $sc = $ws.CreateShortcut($t)
    $sc.TargetPath = $exe
    $sc.Arguments = '"' + $appDir + '"'
    $sc.WorkingDirectory = $appDir
    if (Test-Path -LiteralPath $icon) { $sc.IconLocation = $icon }
    $sc.Description = "Agent 测试版（本地 AI Agent）"
    $sc.Save()
    Write-Host "  已创建快捷方式: $t"
  } catch {
    Write-Host "  [!] 创建失败 $t : $($_.Exception.Message)" -ForegroundColor Yellow
  }
}
Write-Host "快捷方式处理完成。"
