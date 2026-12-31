param([string]$Root = "")
$ErrorActionPreference = "Stop"
if (-not $Root) { $Root = Split-Path -Parent $PSScriptRoot }
$Root = (Resolve-Path -LiteralPath $Root).Path

# 版本号取自 backend/app/core/config.py
$version = "0.4.0"
$cfg = Join-Path $Root "backend\app\core\config.py"
if (Test-Path -LiteralPath $cfg) {
  $m = Select-String -LiteralPath $cfg -Pattern 'version:\s*str\s*=\s*"([^"]+)"' | Select-Object -First 1
  if ($m) { $version = $m.Matches[0].Groups[1].Value }
}

$outDir = Join-Path $Root "releases"
New-Item -ItemType Directory -Force -Path $outDir | Out-Null
# 清掉上次可能残留的暂存目录（压缩完偶发文件句柄未释放导致没删掉）
Get-ChildItem -Path $outDir -Directory -Filter "_stage_*" -ErrorAction SilentlyContinue | ForEach-Object {
  try { Remove-Item -LiteralPath $_.FullName -Recurse -Force -ErrorAction Stop } catch { }
}
$stage = Join-Path $outDir ("_stage_" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Force -Path $stage | Out-Null

Write-Host "打包 Agent 测试版 v$version ..."
# 只带运行与安装需要的文件：不带开发文档、测试、依赖与个人数据
$items = @("backend", "frontend", "desktop", "scripts", "README.md", "LICENSE", "一键安装.bat", "启动Agent.bat")
foreach ($it in $items) {
  $p = Join-Path $Root $it
  if (-not (Test-Path -LiteralPath $p)) { continue }
  $dst = Join-Path $stage $it
  if ((Get-Item -LiteralPath $p).PSIsContainer) {
    & robocopy $p $dst /E /XD .git .venv node_modules __pycache__ data downloads releases electron-data .pytest_cache tmp icon-concepts /NFL /NDL /NJH /NJS /NP | Out-Null
  } else {
    Copy-Item -LiteralPath $p -Destination $dst -Force
  }
}
# 打包脚本自身不进发布包
$stagePkg = Join-Path $stage "scripts\package.ps1"
if (Test-Path -LiteralPath $stagePkg) { Remove-Item -LiteralPath $stagePkg -Force }

$stamp = @"
Agent 测试版 - 便携版 v$version

运行要求（Windows 10/11 64 位）：
  - Python 3.10 - 3.13（安装时勾选 Add python.exe to PATH）
  - Node.js 18+（含 npm）
  - 首次安装需要联网：Python 依赖约 300 MB + Electron 约 270 MB，视网速几分钟到十几分钟

安装步骤：
  1. 把压缩包解压到任意目录（例如桌面或下载文件夹）
  2. 双击「一键安装.bat」：会打开图形安装向导，自动检查 Python / Node.js 与磁盘空间，
     可以选择安装目录（默认 %LOCALAPPDATA%\Programs\AgentStudio），点「开始安装」即可
  3. 安装向导会自动补齐运行依赖、创建桌面 / 开始菜单快捷方式并启动应用
     （命令行方式：一键安装.bat -NoUi -InstallDir "路径" -NoStart -NoShortcuts）
  4. 启动后到「设置」里选供应商并填 API Key（默认 DeepSeek 预设），即可开始对话
  5. 所有数据、下载与产物都保存在安装目录内（data / downloads / electron-data）

说明：
  - 安装不写注册表、不写系统目录；卸载 = 关闭应用后删除安装目录和桌面 / 开始菜单快捷方式
  - 压缩包不含模型 API Key、对话记录与工作区文件，首次启动是全新空白状态
  - 浏览器工具用系统自带的 Microsoft Edge，无需额外下载浏览器内核
"@
Set-Content -Path (Join-Path $stage "使用说明.txt") -Value $stamp -Encoding UTF8
# 仓库根目录也保留一份同步的说明，避免外面那份停留在旧版本
Set-Content -Path (Join-Path $Root "使用说明.txt") -Value $stamp -Encoding UTF8

$zip = Join-Path $outDir ("AgentTest-v$version.zip")
Get-ChildItem -Path $outDir -Filter "AgentTest-v*.zip" -ErrorAction SilentlyContinue | Where-Object { $_.Name -ne "AgentTest-v$version.zip" } | ForEach-Object {
  try { Remove-Item -LiteralPath $_.FullName -Force -ErrorAction Stop } catch { Write-Host "[!] 旧发布包未删除：$($_.FullName)" -ForegroundColor Yellow }
}
if (Test-Path -LiteralPath $zip) { Remove-Item -LiteralPath $zip -Force }
Compress-Archive -Path (Join-Path $stage "*") -DestinationPath $zip -CompressionLevel Optimal
for ($i = 0; $i -lt 5; $i++) {
  try { Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction Stop; break } catch { Start-Sleep -Milliseconds 400 }
}
if (Test-Path -LiteralPath $stage) { Write-Host "[!] 暂存目录未删除：$stage（可手动删除）" -ForegroundColor Yellow }

$size = [math]::Round((Get-Item -LiteralPath $zip).Length / 1MB, 2)
Write-Host "已生成发布包: $zip ($size MB)" -ForegroundColor Green
Write-Host "注意：发布包不含依赖（.venv / node_modules），目标机器首次安装需能联网（或已装好 Python/Node）。"
