# ============================================================
#  Agent 测试版 安装向导 / 安装核心
#  双击「一键安装.bat」→ 图形向导（默认）
#  命令行：powershell -NoProfile -ExecutionPolicy Bypass -File scripts\install.ps1 -NoUi [-InstallDir "路径"] [-NoStart] [-NoShortcuts]
#  说明：不写注册表，不写系统目录；所有文件都放在用户选择的安装目录里。
# ============================================================
param(
  [string]$InstallDir = "",
  [switch]$NoUi,
  [switch]$NoStart,
  [switch]$NoShortcuts,
  [switch]$SkipDeps,
  [switch]$NoPause,
  [string]$LogPath = ""
)

$ErrorActionPreference = 'Stop'
$script:VersionFallback = '0.4.0'
$script:TotalSteps = 7
$script:ScriptDir = $PSScriptRoot
$script:SourceDir = Split-Path -Parent $PSScriptRoot
$script:SelfPath = $PSCommandPath
$script:LogFile = $LogPath
$script:Root = ''
$script:Stage = 'start'

if ($script:LogFile) {
  try { if (Test-Path -LiteralPath $script:LogFile) { Remove-Item -LiteralPath $script:LogFile -Force } } catch { }
}

# ------------------------------------------------------------
#  基础工具
# ------------------------------------------------------------
function Write-Log {
  param([string]$Text = '')
  if ($script:LogFile) {
    try {
      $enc = New-Object System.Text.UTF8Encoding($false)
      [System.IO.File]::AppendAllText($script:LogFile, $Text + "`r`n", $enc)
    } catch { }
  } else {
    try { [Console]::Out.WriteLine($Text) } catch { Write-Host $Text }
  }
}

function Emit-Progress {
  param([int]$Percent)
  if ($script:LogFile) { Write-Log ('@@PROGRESS ' + $Percent) }
}

function Write-Step {
  param([int]$Index, [int]$Percent, [string]$Title)
  Emit-Progress $Percent
  Write-Log ('[{0}/{1}] {2}' -f $Index, $script:TotalSteps, $Title)
}

function Get-AppVersion {
  $cfg = Join-Path $script:SourceDir 'backend\app\core\config.py'
  if (Test-Path -LiteralPath $cfg) {
    $m = Select-String -LiteralPath $cfg -Pattern 'version:\s*str\s*=\s*"([^"]+)"' | Select-Object -First 1
    if ($m) { return $m.Matches[0].Groups[1].Value }
  }
  return $script:VersionFallback
}

function Get-DefaultInstallDir {
  $base = $env:LOCALAPPDATA
  if (-not $base) { $base = $env:USERPROFILE }
  return (Join-Path $base 'Programs\AgentStudio')
}

function Resolve-InstallRoot {
  param([string]$Dir)
  $d = $Dir
  if (-not $d) { $d = Get-DefaultInstallDir }
  $d = [string]$d
  $d = $d.Trim().Trim('"').Trim()
  if (-not $d) { $d = Get-DefaultInstallDir }
  $d = [Environment]::ExpandEnvironmentVariables($d)
  if (-not [System.IO.Path]::IsPathRooted($d)) { $d = Join-Path (Get-Location).Path $d }
  $d = [System.IO.Path]::GetFullPath($d)
  $d = $d.TrimEnd('\')
  if ($d -match '^[A-Za-z]:$') { throw '安装目录不能是磁盘根目录，请选一个文件夹。' }
  if ($d -match '^[A-Za-z]:\\Windows(\\)?$' -or $d -match '^[A-Za-z]:\\Windows\\') { throw '安装目录不能放在系统 Windows 目录里。' }
  if ($d -match '^[A-Za-z]:\\Program Files') { throw '程序会自动创建快捷方式，不需要装到 Program Files；请换一个普通文件夹（例如默认位置）。' }
  return $d
}

function Find-SystemPython {
  $cands = New-Object System.Collections.ArrayList
  $py = Get-Command 'py.exe' -ErrorAction SilentlyContinue
  if ($py) { [void]$cands.Add(@{ Exe = $py.Source; Prefix = @('-3') }) }
  foreach ($n in @('python.exe', 'python3.exe')) {
    $cs = @(Get-Command $n -ErrorAction SilentlyContinue)
    foreach ($c in $cs) {
      if ($c.Source -and $c.Source -notmatch '\\WindowsApps\\') { [void]$cands.Add(@{ Exe = $c.Source; Prefix = @() }) }
    }
  }
  $globs = @()
  if ($env:LOCALAPPDATA) { $globs += (Join-Path $env:LOCALAPPDATA 'Programs\Python\Python3*\python.exe') }
  if ($env:ProgramFiles) { $globs += (Join-Path $env:ProgramFiles 'Python3*\python.exe') }
  $globs += 'C:\Python3*\python.exe'
  foreach ($g in $globs) {
    $items = @(Get-ChildItem -Path $g -ErrorAction SilentlyContinue | Sort-Object Name -Descending)
    foreach ($it in $items) { [void]$cands.Add(@{ Exe = $it.FullName; Prefix = @() }) }
  }
  $good = @()
  $seen = @{}
  foreach ($c in $cands) {
    if (-not (Test-Path -LiteralPath $c.Exe)) { continue }
    $key = (($c.Exe + '|' + (@($c.Prefix) -join ' ')).ToLower())
    if ($seen.ContainsKey($key)) { continue }
    $seen[$key] = $true
    try {
      $probe = @($c.Prefix) + @('-c', "import sys;print('.'.join(map(str,sys.version_info[:3])))")
      $out = @(& $c.Exe @probe 2>$null)
      $ver = ''
      foreach ($line in $out) {
        $s = [string]$line
        if ($s.Trim() -match '^\d+\.\d+\.\d+$') { $ver = $s.Trim(); break }
      }
      if (-not $ver) { continue }
      $parts = $ver.Split('.')
      $maj = [int]$parts[0]
      $min = [int]$parts[1]
      if ($maj -ne 3 -or $min -lt 10) { continue }
      $score = $min
      if ($min -ge 10 -and $min -le 13) { $score = 100 + $min }
      $good += [pscustomobject]@{ Exe = $c.Exe; Prefix = @($c.Prefix); Version = $ver; Minor = $min; Score = $score }
    } catch { }
  }
  if (-not $good -or $good.Count -eq 0) { return $null }
  return (@($good | Sort-Object Score -Descending) | Select-Object -First 1)
}

function Find-NodeTools {
  $node = Get-Command 'node.exe' -ErrorAction SilentlyContinue
  $npm = Get-Command 'npm.cmd' -ErrorAction SilentlyContinue
  if (-not $npm) { $npm = Get-Command 'npm.exe' -ErrorAction SilentlyContinue }
  $nodeSrc = ''
  $nodeVer = ''
  if ($node) {
    $nodeSrc = [string]$node.Source
    try { $nodeVer = [string](@(& $node.Source --version 2>$null) | Select-Object -First 1) } catch { }
  }
  $npmSrc = ''
  $npmVer = ''
  if ($npm) {
    $npmSrc = [string]$npm.Source
    try { $npmVer = [string](@(& $npm.Source --version 2>$null) | Select-Object -First 1) } catch { }
  }
  return [pscustomobject]@{ NodeExe = $nodeSrc; NodeVersion = $nodeVer.Trim(); NpmExe = $npmSrc; NpmVersion = $npmVer.Trim() }
}

function Get-DiskInfo {
  param([string]$Path)
  try {
    $rootPath = [System.IO.Path]::GetPathRoot($Path)
    if (-not $rootPath) { $rootPath = ([string]$env:SystemDrive) + '\' }
    $di = New-Object System.IO.DriveInfo($rootPath)
    if ($di.IsReady) {
      $name = $di.Name.TrimEnd('\')
      $gb = [math]::Round($di.AvailableFreeSpace / 1GB, 1)
      return [pscustomobject]@{ Drive = $name; FreeGB = $gb }
    }
  } catch { }
  return [pscustomobject]@{ Drive = ''; FreeGB = -1 }
}

# ------------------------------------------------------------
#  安装核心（控制台与图形向导共用）
# ------------------------------------------------------------
function Invoke-InstallCore {
  $root = Resolve-InstallRoot $InstallDir
  $script:Root = $root
  $src = (Resolve-Path -LiteralPath $script:SourceDir).Path.TrimEnd('\')
  $srcLower = $src.ToLower()
  $rootLower = $root.ToLower()

  Write-Log ''
  Write-Log ('Agent 测试版 v{0} 开始安装' -f (Get-AppVersion))
  Write-Log ('  程序来源：{0}' -f $src)
  Write-Log ('  安装目录：{0}' -f $root)
  Write-Log ''

  # 1 复制文件 --------------------------------------------------
  $script:Stage = 'copy'
  Write-Step 1 5 '准备安装目录'
  if ($rootLower -eq $srcLower) {
    Write-Log '  就在当前目录安装，跳过复制。'
  } else {
    if ($rootLower.StartsWith($srcLower + '\')) { throw '安装目录不能放在解压目录里面，请换一个文件夹。' }
    if ($srcLower.StartsWith($rootLower + '\')) { throw '安装目录不能是解压目录的上级目录，请换一个空文件夹。' }
    if (-not (Test-Path -LiteralPath $root)) { New-Item -ItemType Directory -Force -Path $root | Out-Null }
    & robocopy $src $root /E /XD .git .venv node_modules data downloads releases electron-data __pycache__ .pytest_cache /NFL /NDL /NJH /NJS /NP | Out-Null
    $rc = $LASTEXITCODE
    if ($rc -ge 8) { throw ('复制文件失败（错误码 {0}）。请确认没有旧版本在运行、目标目录可写且磁盘空间充足。' -f $rc) }
    Write-Log '  程序文件已复制。'
  }
  foreach ($d in @('data', 'downloads')) {
    $p = Join-Path $root $d
    if (-not (Test-Path -LiteralPath $p)) { New-Item -ItemType Directory -Force -Path $p | Out-Null }
  }
  Emit-Progress 14

  # 2 Python 运行环境 ------------------------------------------
  $script:Stage = 'python'
  Write-Step 2 18 '检查 Python 运行环境'
  $venvDir = Join-Path $root 'backend\.venv'
  $venvPy = Join-Path $venvDir 'Scripts\python.exe'
  if (Test-Path -LiteralPath $venvPy) {
    Write-Log '  Python 运行环境已存在，跳过创建。'
  } else {
    $py = Find-SystemPython
    if (-not $py) {
      throw '未找到 Python 3.10 及以上版本。请先安装 Python（https://www.python.org/downloads/windows/），安装时勾选「Add python.exe to PATH」，装好后再运行安装程序。'
    }
    Write-Log ('  使用 Python {0}（{1}）' -f $py.Version, $py.Exe)
    if ($py.Minor -gt 13) {
      Write-Log ('  提示：检测到 Python {0}；若个别依赖装不上，建议改用 Python 3.10–3.13。' -f $py.Version)
    }
    $venvArgs = @($py.Prefix) + @('-m', 'venv', $venvDir)
    & $py.Exe @venvArgs 2>&1 | Out-Null
    if (-not (Test-Path -LiteralPath $venvPy)) {
      Write-Log '  首次创建虚拟环境未成功，尝试补齐 ensurepip 后重试…'
      & $py.Exe @($py.Prefix) -m ensurepip --upgrade 2>&1 | Out-Null
      & $py.Exe @venvArgs 2>&1 | Out-Null
    }
    if (-not (Test-Path -LiteralPath $venvPy)) {
      throw '创建 Python 虚拟环境失败。请确认 Python 安装完整（命令行执行 python --version 正常）后重试。'
    }
    Write-Log '  Python 运行环境已创建。'
  }
  Emit-Progress 30

  # 3 Python 依赖 ----------------------------------------------
  $script:Stage = 'pip'
  Write-Step 3 32 '安装 Python 依赖'
  if ($SkipDeps) {
    Write-Log '  （调试模式：跳过依赖安装）'
  } else {
    $req = Join-Path $root 'backend\requirements.txt'
    $probe = "import importlib.util as u;mods='fastapi uvicorn sqlalchemy aiosqlite pydantic_settings httpx multipart cryptography langchain_core langchain_openai langgraph bs4 pptx docx openpyxl reportlab PIL matplotlib playwright pypdf pandas numpy'.split();miss=[m for m in mods if u.find_spec(m) is None];print(','.join(miss) if miss else 'OK')"
    $miss = [string](@(& $venvPy -c $probe 2>$null) | Select-Object -First 1)
    if ($miss.Trim() -eq 'OK') {
      Write-Log '  运行依赖已就绪。'
    } else {
      if ($miss.Trim()) { Write-Log ('  缺少依赖：{0}' -f $miss.Trim()) }
      Write-Log '  正在下载安装运行依赖（约 300 MB，首次需要几分钟，请耐心等待）…'
      & $venvPy -m pip install --disable-pip-version-check -q -r $req 2>&1 | Out-Null
      if ($LASTEXITCODE -ne 0) {
        Write-Log '  默认源失败，改用清华镜像重试…'
        & $venvPy -m pip install --disable-pip-version-check -q -r $req -i https://pypi.tuna.tsinghua.edu.cn/simple 2>&1 | Out-Null
        if ($LASTEXITCODE -ne 0) { throw 'Python 依赖安装失败，请检查网络连接后重试。' }
      }
      Write-Log '  Python 依赖安装完成。'
    }
  }
  Emit-Progress 56

  # 4 桌面端 Electron ------------------------------------------
  $script:Stage = 'electron'
  Write-Step 4 58 '安装桌面端 Electron'
  $desktopDir = Join-Path $root 'desktop'
  $exe = Join-Path $desktopDir 'node_modules\electron\dist\electron.exe'
  if ($SkipDeps) {
    Write-Log '  （调试模式：跳过 Electron 安装）'
  } elseif (Test-Path -LiteralPath $exe) {
    Write-Log '  Electron 已就绪。'
  } else {
    $nt = Find-NodeTools
    if (-not $nt.NodeExe -or -not $nt.NpmExe) {
      throw '未找到 Node.js / npm。请先安装 Node.js 18 或更高版本（https://nodejs.org/），装好后重新运行安装程序。'
    }
    Write-Log ('  检测到 Node.js {0} / npm {1}' -f $nt.NodeVersion, $nt.NpmVersion)
    Write-Log '  正在下载安装 Electron（约 270 MB，首次需要几分钟）…'
    $oldMirror = $env:ELECTRON_MIRROR
    if (-not $env:ELECTRON_MIRROR) { $env:ELECTRON_MIRROR = 'https://npmmirror.com/mirrors/electron/' }
    Push-Location $desktopDir
    try {
      & $nt.NpmExe install --no-audit --no-fund 2>&1 | Out-Null
      if (-not (Test-Path -LiteralPath $exe)) {
        Write-Log '  镜像源未拿到 Electron，改用官方源重试…'
        if ($oldMirror) { $env:ELECTRON_MIRROR = $oldMirror } else { Remove-Item Env:ELECTRON_MIRROR -ErrorAction SilentlyContinue }
        $electronDir = Join-Path $desktopDir 'node_modules\electron'
        if (Test-Path -LiteralPath $electronDir) { Remove-Item -LiteralPath $electronDir -Recurse -Force -ErrorAction SilentlyContinue }
        & $nt.NpmExe install --no-audit --no-fund 2>&1 | Out-Null
      }
    } finally {
      Pop-Location
      if ($oldMirror) { $env:ELECTRON_MIRROR = $oldMirror } else { Remove-Item Env:ELECTRON_MIRROR -ErrorAction SilentlyContinue }
    }
    if (-not (Test-Path -LiteralPath $exe)) {
      throw 'Electron 安装失败。请检查网络后重试；也可以在命令行设置 ELECTRON_MIRROR 指向可用镜像再运行安装程序。'
    }
    Write-Log '  桌面端已就绪。'
  }
  Emit-Progress 78

  # 5 前端页面 --------------------------------------------------
  $script:Stage = 'frontend'
  Write-Step 5 80 '准备前端页面'
  $indexHtml = Join-Path $root 'frontend\dist\index.html'
  if ($SkipDeps) {
    Write-Log '  （调试模式：跳过前端准备）'
  } elseif (Test-Path -LiteralPath $indexHtml) {
    Write-Log '  前端页面已就绪。'
  } else {
    $nt = Find-NodeTools
    if (-not $nt.NpmExe) { throw '未找到 npm，无法构建前端页面。请安装 Node.js 18+ 后重试。' }
    Write-Log '  正在构建前端页面（约需半分钟）…'
    Push-Location (Join-Path $root 'frontend')
    try {
      & $nt.NpmExe install --no-audit --no-fund 2>&1 | Out-Null
      & $nt.NpmExe run build 2>&1 | Out-Null
    } finally { Pop-Location }
    if (-not (Test-Path -LiteralPath $indexHtml)) { throw '前端页面构建失败，请确认 Node.js 版本为 18 或更高后重试。' }
    Write-Log '  前端页面已就绪。'
  }
  Emit-Progress 90

  # 6 迁移旧数据 + 快捷方式 ------------------------------------
  $script:Stage = 'shortcuts'
  Write-Step 6 92 '迁移旧数据并创建快捷方式'
  try {
    $oldData = Join-Path $env:APPDATA 'agent-studio\data'
    $oldDb = Join-Path $oldData 'app.db'
    $newDb = Join-Path $root 'data\app.db'
    if (-not (Test-Path -LiteralPath $newDb) -and (Test-Path -LiteralPath $oldDb)) {
      Write-Log '  发现旧版本的数据，正在迁移…'
      & robocopy $oldData (Join-Path $root 'data') /E /NFL /NDL /NJH /NJS /NP | Out-Null
    }
  } catch { }
  if ($NoShortcuts) {
    Write-Log '  已跳过创建快捷方式。'
  } else {
    $ms = Join-Path $script:ScriptDir 'make-shortcuts.ps1'
    if (Test-Path -LiteralPath $ms) {
      & $ms -Root $root | Out-Null
      Write-Log '  已创建桌面与开始菜单快捷方式。'
    } else {
      Write-Log '  未找到 make-shortcuts.ps1，跳过创建快捷方式。'
    }
  }
  Emit-Progress 97

  # 7 启动 ------------------------------------------------------
  $script:Stage = 'launch'
  Write-Step 7 98 '收尾'
  if ($NoStart) {
    Write-Log '  已按设置跳过启动。'
  } elseif (-not (Test-Path -LiteralPath $exe)) {
    Write-Log '  未找到 Electron，跳过启动。'
  } else {
    Write-Log '  正在启动 Agent 测试版…'
    $env:ELECTRON_RUN_AS_NODE = $null
    Start-Process -FilePath $exe -ArgumentList ('"' + $desktopDir + '"') | Out-Null
  }
  Emit-Progress 100
  Write-Log ''
  Write-Log ('@@OK 安装完成：' + $root)
}

# ------------------------------------------------------------
#  控制台交互模式（图形向导不可用时的回退）
# ------------------------------------------------------------
function Invoke-ConsoleWizard {
  Write-Host ''
  Write-Host ('  Agent 测试版 v{0} 安装向导' -f (Get-AppVersion))
  Write-Host '  --------------------------------------------------'
  $py = Find-SystemPython
  $nt = Find-NodeTools
  if ($py) { Write-Host ('  [正常] Python {0}  ({1})' -f $py.Version, $py.Exe) }
  else { Write-Host '  [缺失] 未检测到 Python 3.10+，请先安装：https://www.python.org/downloads/windows/' }
  if ($nt.NodeExe -and $nt.NpmExe) { Write-Host ('  [正常] Node.js {0} / npm {1}' -f $nt.NodeVersion, $nt.NpmVersion) }
  else { Write-Host '  [缺失] 未检测到 Node.js / npm，请先安装：https://nodejs.org/' }
  Write-Host ''
  $def = Get-DefaultInstallDir
  $input1 = Read-Host ('  安装目录（直接回车使用默认：{0}；输入 q 取消）' -f $def)
  if ($input1 -and $input1.Trim().ToLower() -eq 'q') { Write-Host '  已取消安装。'; return }
  if ($input1 -and $input1.Trim()) { $script:InstallDir = $input1.Trim().Trim('"') }
  $a1 = Read-Host '  创建桌面与开始菜单快捷方式？直接回车=是，输入 n=否'
  if ($a1 -and $a1.Trim().ToLower().StartsWith('n')) { $script:NoShortcuts = $true }
  $a2 = Read-Host '  安装完成后立即启动？直接回车=是，输入 n=否'
  if ($a2 -and $a2.Trim().ToLower().StartsWith('n')) { $script:NoStart = $true }
  Write-Host ''
  Invoke-InstallCore
}

# ------------------------------------------------------------
#  图形安装向导（WinForms）
# ------------------------------------------------------------
function Start-Wizard {
  Add-Type -AssemblyName System.Windows.Forms
  Add-Type -AssemblyName System.Drawing
  [System.Windows.Forms.Application]::EnableVisualStyles()

  $C_Bg = [System.Drawing.ColorTranslator]::FromHtml('#F6F5F2')
  $C_Card = [System.Drawing.Color]::White
  $C_Text = [System.Drawing.ColorTranslator]::FromHtml('#1F1B16')
  $C_Sub = [System.Drawing.ColorTranslator]::FromHtml('#6B645A')
  $C_Mut = [System.Drawing.ColorTranslator]::FromHtml('#9A9389')
  $C_Pri = [System.Drawing.ColorTranslator]::FromHtml('#9A6218')
  $C_PriHi = [System.Drawing.ColorTranslator]::FromHtml('#824F10')
  $C_Ok = [System.Drawing.ColorTranslator]::FromHtml('#2F8F6B')
  $C_Err = [System.Drawing.ColorTranslator]::FromHtml('#C2410C')
  $C_Warn = [System.Drawing.ColorTranslator]::FromHtml('#B8862B')
  $C_Dark = [System.Drawing.ColorTranslator]::FromHtml('#1F1B16')
  $C_Line = [System.Drawing.ColorTranslator]::FromHtml('#E8E5DF')
  $C_Hover = [System.Drawing.ColorTranslator]::FromHtml('#F3F1EC')
  $C_Border = [System.Drawing.ColorTranslator]::FromHtml('#D8D4CB')

  $script:cText = $C_Text; $script:cSub = $C_Sub; $script:cMut = $C_Mut
  $script:cPri = $C_Pri; $script:cOk = $C_Ok; $script:cErr = $C_Err; $script:cWarn = $C_Warn
  $script:uFail = ''; $script:uStopped = $false; $script:uLogIndex = 0
  $script:uProc = $null; $script:uLogFile = ''; $script:uOkMsg = ''

  function New-UiLabel {
    param([string]$Text, [int]$X, [int]$Y, [int]$W, [int]$H, [single]$Size = 9, [bool]$Bold = $false, $Color = $null, [string]$Back = '')
    $l = New-Object System.Windows.Forms.Label
    $l.Text = $Text
    $l.Location = New-Object System.Drawing.Point($X, $Y)
    $l.Size = New-Object System.Drawing.Size($W, $H)
    $style = [System.Drawing.FontStyle]::Regular
    if ($Bold) { $style = [System.Drawing.FontStyle]::Bold }
    $l.Font = New-Object System.Drawing.Font('Microsoft YaHei UI', $Size, $style)
    if ($Color) { $l.ForeColor = $Color }
    if ($Back) { $l.BackColor = [System.Drawing.ColorTranslator]::FromHtml($Back) } else { $l.BackColor = [System.Drawing.Color]::Transparent }
    return $l
  }

  function New-UiButton {
    param([string]$Text, [int]$X, [int]$Y, [int]$W, [int]$H, [bool]$Primary = $false)
    $b = New-Object System.Windows.Forms.Button
    $b.Text = $Text
    $b.Location = New-Object System.Drawing.Point($X, $Y)
    $b.Size = New-Object System.Drawing.Size($W, $H)
    $b.FlatStyle = [System.Windows.Forms.FlatStyle]::Flat
    $b.Cursor = [System.Windows.Forms.Cursors]::Hand
    $b.UseVisualStyleBackColor = $false
    if ($Primary) {
      $b.BackColor = $C_Pri
      $b.ForeColor = [System.Drawing.Color]::White
      $b.FlatAppearance.BorderSize = 0
      $b.FlatAppearance.MouseOverBackColor = $C_PriHi
      $b.FlatAppearance.MouseDownBackColor = $C_PriHi
      $b.Font = New-Object System.Drawing.Font('Microsoft YaHei UI', 10, [System.Drawing.FontStyle]::Bold)
    } else {
      $b.BackColor = [System.Drawing.Color]::White
      $b.ForeColor = $C_Text
      $b.FlatAppearance.BorderSize = 1
      $b.FlatAppearance.BorderColor = $C_Border
      $b.FlatAppearance.MouseOverBackColor = $C_Hover
      $b.Font = New-Object System.Drawing.Font('Microsoft YaHei UI', 9.5)
    }
    return $b
  }

  # ---------------- 表单 ----------------
  $form = New-Object System.Windows.Forms.Form
  $form.Text = 'Agent 测试版 · 安装向导'
  $form.ClientSize = New-Object System.Drawing.Size(720, 630)
  $form.FormBorderStyle = [System.Windows.Forms.FormBorderStyle]::FixedSingle
  $form.MaximizeBox = $false
  $form.StartPosition = [System.Windows.Forms.FormStartPosition]::CenterScreen
  $form.BackColor = $C_Bg
  $form.Font = New-Object System.Drawing.Font('Microsoft YaHei UI', 9)
  $script:uForm = $form
  try {
    $icoPath = Join-Path $script:SourceDir 'desktop\assets\icon.ico'
    if (Test-Path -LiteralPath $icoPath) { $form.Icon = New-Object System.Drawing.Icon($icoPath) }
  } catch { }

  # 顶部横幅
  $banner = New-Object System.Windows.Forms.Panel
  $banner.Dock = [System.Windows.Forms.DockStyle]::Top
  $banner.Height = 76
  $banner.BackColor = [System.Drawing.Color]::White
  $form.Controls.Add($banner)
  $logo = New-Object System.Windows.Forms.Panel
  $logo.Location = New-Object System.Drawing.Point(22, 20)
  $logo.Size = New-Object System.Drawing.Size(36, 36)
  $logo.BackColor = $C_Dark
  $banner.Controls.Add($logo)
  $logoStar = New-UiLabel '✦' 0 0 36 36 14 $false ([System.Drawing.ColorTranslator]::FromHtml('#E0B15E')) '#1F1B16'
  $logoStar.TextAlign = [System.Drawing.ContentAlignment]::MiddleCenter
  $logo.Controls.Add($logoStar)
  $script:uTitleLabel = New-UiLabel 'Agent 测试版 · 安装向导' 72 13 560 28 14 $true $C_Text
  $banner.Controls.Add($script:uTitleLabel)
  $script:uSubLabel = New-UiLabel ('v' + (Get-AppVersion) + ' · 本地运行，对话与数据都保存在安装目录里') 74 42 620 20 8.5 $false $C_Sub
  $banner.Controls.Add($script:uSubLabel)
  $lineTop = New-Object System.Windows.Forms.Panel
  $lineTop.Dock = [System.Windows.Forms.DockStyle]::Bottom
  $lineTop.Height = 1
  $lineTop.BackColor = $C_Line
  $banner.Controls.Add($lineTop)

  # ---------------- 页面 1：设置 ----------------
  $pageSetup = New-Object System.Windows.Forms.Panel
  $pageSetup.Dock = [System.Windows.Forms.DockStyle]::Fill
  $pageSetup.BackColor = $C_Bg
  $form.Controls.Add($pageSetup)
  $pageSetup.BringToFront()
  $script:uPageSetup = $pageSetup

  $pageSetup.Controls.Add((New-UiLabel '① 环境检查' 24 16 300 22 10 $true $C_Text))
  $card = New-Object System.Windows.Forms.Panel
  $card.Location = New-Object System.Drawing.Point(24, 42)
  $card.Size = New-Object System.Drawing.Size(672, 120)
  $card.BackColor = $C_Card
  $pageSetup.Controls.Add($card)

  $script:uPyDot = New-UiLabel '●' 14 12 16 20 10 $false $C_Sub
  $script:uPyName = New-UiLabel 'Python 3' 34 12 86 20 9 $true $C_Text
  $script:uPyDetail = New-UiLabel '' 122 12 434 20 8.5 $false $C_Sub
  $script:uPyDetail.AutoEllipsis = $true
  $script:uNodeDot = New-UiLabel '●' 14 46 16 20 10 $false $C_Sub
  $script:uNodeName = New-UiLabel 'Node.js' 34 46 86 20 9 $true $C_Text
  $script:uNodeDetail = New-UiLabel '' 122 46 434 20 8.5 $false $C_Sub
  $script:uNodeDetail.AutoEllipsis = $true
  $script:uDiskDot = New-UiLabel '●' 14 80 16 20 10 $false $C_Sub
  $script:uDiskName = New-UiLabel '磁盘空间' 34 80 86 20 9 $true $C_Text
  $script:uDiskDetail = New-UiLabel '' 122 80 434 20 8.5 $false $C_Sub
  $script:uDiskDetail.AutoEllipsis = $true
  $card.Controls.AddRange(@($script:uPyDot, $script:uPyName, $script:uPyDetail, $script:uNodeDot, $script:uNodeName, $script:uNodeDetail, $script:uDiskDot, $script:uDiskName, $script:uDiskDetail))

  $btnRefresh = New-UiButton '重新检测' 572 10 84 28
  $card.Controls.Add($btnRefresh)

  # 下载链接
  $lnkPy = New-Object System.Windows.Forms.LinkLabel
  $lnkPy.Text = '未安装？打开 Python 下载页'
  $lnkPy.Location = New-Object System.Drawing.Point(28, 168)
  $lnkPy.Size = New-Object System.Drawing.Size(210, 18)
  $lnkPy.Font = New-Object System.Drawing.Font('Microsoft YaHei UI', 8.5)
  $lnkPy.LinkColor = $C_Pri
  $lnkPy.ActiveLinkColor = $C_PriHi
  $lnkPy.LinkBehavior = [System.Windows.Forms.LinkBehavior]::HoverUnderline
  $lnkPy.BackColor = [System.Drawing.Color]::Transparent
  $pageSetup.Controls.Add($lnkPy)
  $lnkNode = New-Object System.Windows.Forms.LinkLabel
  $lnkNode.Text = '打开 Node.js 下载页'
  $lnkNode.Location = New-Object System.Drawing.Point(250, 168)
  $lnkNode.Size = New-Object System.Drawing.Size(170, 18)
  $lnkNode.Font = New-Object System.Drawing.Font('Microsoft YaHei UI', 8.5)
  $lnkNode.LinkColor = $C_Pri
  $lnkNode.ActiveLinkColor = $C_PriHi
  $lnkNode.LinkBehavior = [System.Windows.Forms.LinkBehavior]::HoverUnderline
  $lnkNode.BackColor = [System.Drawing.Color]::Transparent
  $pageSetup.Controls.Add($lnkNode)

  $pageSetup.Controls.Add((New-UiLabel '② 安装位置' 24 196 300 22 10 $true $C_Text))
  $script:uDirBox = New-Object System.Windows.Forms.TextBox
  $script:uDirBox.Location = New-Object System.Drawing.Point(24, 220)
  $script:uDirBox.Size = New-Object System.Drawing.Size(560, 28)
  $script:uDirBox.Font = New-Object System.Drawing.Font('Microsoft YaHei UI', 9.5)
  $script:uDirBox.Text = (Get-DefaultInstallDir)
  $pageSetup.Controls.Add($script:uDirBox)
  $btnBrowse = New-UiButton '浏览…' 592 218 104 30
  $pageSetup.Controls.Add($btnBrowse)
  $hintDir = New-UiLabel '保留默认即可，也可以换成别的空文件夹。卸载 = 删掉安装目录和快捷方式，不写注册表、不写系统目录。' 24 254 672 20 8.5 $false $C_Sub
  $pageSetup.Controls.Add($hintDir)

  $pageSetup.Controls.Add((New-UiLabel '③ 安装选项' 24 286 300 22 10 $true $C_Text))
  $script:uCbShortcuts = New-Object System.Windows.Forms.CheckBox
  $script:uCbShortcuts.Text = '创建桌面与开始菜单快捷方式'
  $script:uCbShortcuts.Location = New-Object System.Drawing.Point(24, 310)
  $script:uCbShortcuts.Size = New-Object System.Drawing.Size(280, 24)
  $script:uCbShortcuts.Checked = $true
  $script:uCbShortcuts.BackColor = [System.Drawing.Color]::Transparent
  $pageSetup.Controls.Add($script:uCbShortcuts)
  $script:uCbStart = New-Object System.Windows.Forms.CheckBox
  $script:uCbStart.Text = '安装完成后立即启动 Agent 测试版'
  $script:uCbStart.Location = New-Object System.Drawing.Point(340, 310)
  $script:uCbStart.Size = New-Object System.Drawing.Size(300, 24)
  $script:uCbStart.Checked = -not $NoStart
  $script:uCbStart.BackColor = [System.Drawing.Color]::Transparent
  $pageSetup.Controls.Add($script:uCbStart)
  $hintOpts = New-UiLabel '首次安装需要联网下载运行依赖（约 570 MB），视网速需要几分钟到十几分钟；已经装好的部分会自动跳过。' 24 338 672 20 8.5 $false $C_Sub
  $pageSetup.Controls.Add($hintOpts)

  $hintFoot = New-UiLabel '不会修改系统设置，也不会在后台上传任何数据。' 24 512 360 20 8.5 $false $C_Mut
  $pageSetup.Controls.Add($hintFoot)
  $script:uBtnInstall = New-UiButton '开始安装' 536 496 160 38 $true
  $pageSetup.Controls.Add($script:uBtnInstall)
  $btnExit = New-UiButton '退出' 436 496 88 38
  $pageSetup.Controls.Add($btnExit)

  # ---------------- 页面 2：进度 ----------------
  $pageRun = New-Object System.Windows.Forms.Panel
  $pageRun.Dock = [System.Windows.Forms.DockStyle]::Fill
  $pageRun.BackColor = $C_Bg
  $pageRun.Visible = $false
  $form.Controls.Add($pageRun)
  $pageRun.BringToFront()
  $script:uPageRun = $pageRun

  $script:uRunTitle = New-UiLabel '正在安装' 24 14 500 26 11 $true $C_Text
  $pageRun.Controls.Add($script:uRunTitle)
  $script:uRunSub = New-UiLabel '' 24 42 672 20 8.5 $false $C_Sub
  $script:uRunSub.AutoEllipsis = $true
  $pageRun.Controls.Add($script:uRunSub)
  $script:uBar = New-Object System.Windows.Forms.ProgressBar
  $script:uBar.Location = New-Object System.Drawing.Point(24, 70)
  $script:uBar.Size = New-Object System.Drawing.Size(672, 16)
  $script:uBar.Minimum = 0
  $script:uBar.Maximum = 100
  $pageRun.Controls.Add($script:uBar)
  $script:uLogBox = New-Object System.Windows.Forms.TextBox
  $script:uLogBox.Location = New-Object System.Drawing.Point(24, 98)
  $script:uLogBox.Size = New-Object System.Drawing.Size(672, 372)
  $script:uLogBox.Multiline = $true
  $script:uLogBox.ReadOnly = $true
  $script:uLogBox.ScrollBars = [System.Windows.Forms.ScrollBars]::Vertical
  $script:uLogBox.BackColor = [System.Drawing.Color]::White
  $script:uLogBox.BorderStyle = [System.Windows.Forms.BorderStyle]::FixedSingle
  $script:uLogBox.Font = New-Object System.Drawing.Font('Consolas', 9)
  $script:uLogBox.ForeColor = $C_Text
  $pageRun.Controls.Add($script:uLogBox)
  $script:uRunStatus = New-UiLabel '准备中…' 24 482 360 24 9.5 $true $C_Sub
  $pageRun.Controls.Add($script:uRunStatus)

  $script:uBtnStop = New-UiButton '停止安装' 560 492 136 36
  $script:uBtnStop.Visible = $false
  $pageRun.Controls.Add($script:uBtnStop)
  $script:uBtnRetry = New-UiButton '重试' 506 492 100 36 $true
  $script:uBtnRetry.Visible = $false
  $pageRun.Controls.Add($script:uBtnRetry)
  $script:uBtnClose = New-UiButton '关闭' 614 492 82 36
  $script:uBtnClose.Visible = $false
  $pageRun.Controls.Add($script:uBtnClose)
  $script:uBtnOpen = New-UiButton '打开安装目录' 386 492 112 36
  $script:uBtnOpen.Visible = $false
  $pageRun.Controls.Add($script:uBtnOpen)
  $script:uBtnLaunch = New-UiButton '启动应用' 504 492 100 36 $true
  $script:uBtnLaunch.Visible = $false
  $pageRun.Controls.Add($script:uBtnLaunch)

  # ---------------- 逻辑 ----------------
  function Update-EnvUi {
    $py = Find-SystemPython
    if ($py) {
      $script:uPyDot.ForeColor = $script:cOk
      $script:uPyDetail.Text = ('Python {0} · 已就绪   {1}' -f $py.Version, $py.Exe)
      $script:uPyDetail.ForeColor = $script:cText
    } else {
      $script:uPyDot.ForeColor = $script:cErr
      $script:uPyDetail.Text = '未检测到 Python 3.10+，请先安装（安装时勾选 Add python.exe to PATH）'
      $script:uPyDetail.ForeColor = $script:cErr
    }
    $nt = Find-NodeTools
    if ($nt.NodeExe -and $nt.NpmExe) {
      $script:uNodeDot.ForeColor = $script:cOk
      $script:uNodeDetail.Text = ('Node.js {0} · npm {1} · 已就绪' -f $nt.NodeVersion, $nt.NpmVersion)
      $script:uNodeDetail.ForeColor = $script:cText
    } elseif ($nt.NodeExe) {
      $script:uNodeDot.ForeColor = $script:cWarn
      $script:uNodeDetail.Text = ('Node.js {0} 已安装，但没有找到 npm，请重新安装 Node.js' -f $nt.NodeVersion)
      $script:uNodeDetail.ForeColor = $script:cWarn
    } else {
      $script:uNodeDot.ForeColor = $script:cErr
      $script:uNodeDetail.Text = '未检测到 Node.js 18+，请先安装（自带 npm）'
      $script:uNodeDetail.ForeColor = $script:cErr
    }
    $d = Get-DiskInfo ($script:uDirBox.Text)
    if ($d.FreeGB -ge 0) {
      if ($d.FreeGB -ge 3) { $script:uDiskDot.ForeColor = $script:cOk } else { $script:uDiskDot.ForeColor = $script:cWarn }
      $script:uDiskDetail.Text = ('{0}: 可用 {1} GB（安装约需 1.2 GB）' -f $d.Drive, $d.FreeGB)
      $script:uDiskDetail.ForeColor = $script:cText
    } else {
      $script:uDiskDot.ForeColor = $script:cWarn
      $script:uDiskDetail.Text = '读不到磁盘可用空间（不影响继续安装）'
      $script:uDiskDetail.ForeColor = $script:cSub
    }
  }

  function Read-NewLogLines {
    if (-not $script:uLogFile) { return }
    if (-not (Test-Path -LiteralPath $script:uLogFile)) { return }
    $lines = @(Get-Content -LiteralPath $script:uLogFile -Encoding UTF8 -ErrorAction SilentlyContinue)
    $count = $lines.Count
    if ($count -le $script:uLogIndex) { return }
    if ($script:uLogIndex -lt 0) { $script:uLogIndex = 0 }
    while ($script:uLogIndex -lt $count) {
      $line = [string]$lines[$script:uLogIndex]
      $script:uLogIndex = $script:uLogIndex + 1
      if ($line -match '^@@PROGRESS\s+(\d+)') {
        $v = [int]$Matches[1]
        if ($v -ge 0 -and $v -le 100) { $script:uBar.Value = $v }
      } elseif ($line -match '^@@FAIL\s*(.*)$') {
        $script:uFail = $Matches[1]
      } elseif ($line -match '^@@OK\s*(.*)$') {
        $script:uOkMsg = $Matches[1]
      } elseif ($line.Trim() -ne '') {
        $script:uLogBox.AppendText($line + "`r`n")
      }
    }
    $script:uLogBox.SelectionStart = $script:uLogBox.TextLength
    $script:uLogBox.ScrollToCaret()
  }

  function Set-RunButtons {
    param([string]$State)
    $script:uBtnStop.Visible = $false
    $script:uBtnRetry.Visible = $false
    $script:uBtnClose.Visible = $false
    $script:uBtnOpen.Visible = $false
    $script:uBtnLaunch.Visible = $false
    if ($State -eq 'running') { $script:uBtnStop.Visible = $true; $script:uBtnStop.Enabled = $true }
    elseif ($State -eq 'success') { $script:uBtnOpen.Visible = $true; $script:uBtnLaunch.Visible = $true; $script:uBtnClose.Visible = $true }
    elseif ($State -eq 'fail') { $script:uBtnRetry.Visible = $true; $script:uBtnClose.Visible = $true }
  }

  function Start-InstallRun {
    $target = [string]$script:uDirBox.Text
    try { $target = Resolve-InstallRoot $target }
    catch {
      $msg = $_.Exception.Message
      [System.Windows.Forms.MessageBox]::Show($msg, '安装目录', [System.Windows.Forms.MessageBoxButtons]::OK, [System.Windows.Forms.MessageBoxIcon]::Warning) | Out-Null
      return
    }
    $py = Find-SystemPython
    if (-not $py) {
      $r = [System.Windows.Forms.MessageBox]::Show("未检测到 Python 3.10 及以上版本。`n`n安装前需要先装好 Python（推荐 3.10–3.13），是否现在打开官方下载页？`n装好后回到这个窗口点「重新检测」再继续。", '缺少 Python', [System.Windows.Forms.MessageBoxButtons]::YesNo, [System.Windows.Forms.MessageBoxIcon]::Warning)
      if ($r -eq [System.Windows.Forms.DialogResult]::Yes) { Start-Process 'https://www.python.org/downloads/windows/' }
      return
    }
    $nt = Find-NodeTools
    if (-not ($nt.NodeExe -and $nt.NpmExe)) {
      $r = [System.Windows.Forms.MessageBox]::Show("未检测到 Node.js / npm。`n`n安装前需要先装好 Node.js 18 或更高版本，是否现在打开官方下载页？`n装好后回到这个窗口点「重新检测」再继续。", '缺少 Node.js', [System.Windows.Forms.MessageBoxButtons]::YesNo, [System.Windows.Forms.MessageBoxIcon]::Warning)
      if ($r -eq [System.Windows.Forms.DialogResult]::Yes) { Start-Process 'https://nodejs.org/' }
      return
    }
    $disk = Get-DiskInfo $target
    if ($disk.FreeGB -ge 0 -and $disk.FreeGB -lt 3) {
      $r = [System.Windows.Forms.MessageBox]::Show(('{0}: 可用空间只有 {1} GB，建议至少 3 GB。`n`n仍然继续吗？' -f $disk.Drive, $disk.FreeGB), '磁盘空间偏小', [System.Windows.Forms.MessageBoxButtons]::YesNo, [System.Windows.Forms.MessageBoxIcon]::Warning)
      if ($r -ne [System.Windows.Forms.DialogResult]::Yes) { return }
    }
    if ((Test-Path -LiteralPath $target) -and -not (Test-Path -LiteralPath (Join-Path $target 'backend\server.py'))) {
      $existing = @(Get-ChildItem -LiteralPath $target -Force -ErrorAction SilentlyContinue)
      if ($existing.Count -gt 0) {
        $r = [System.Windows.Forms.MessageBox]::Show(("目录已存在且不为空：`n{0}`n`n继续会把程序文件写入这个目录，是否继续？" -f $target), '安装目录已存在', [System.Windows.Forms.MessageBoxButtons]::YesNo, [System.Windows.Forms.MessageBoxIcon]::Question)
        if ($r -ne [System.Windows.Forms.DialogResult]::Yes) { return }
      }
    }

    $script:uDirBox.Text = $target
    $script:uWantedDir = $target
    $script:uWantedShortcuts = [bool]$script:uCbShortcuts.Checked
    $script:uWantedStart = [bool]$script:uCbStart.Checked

    $script:uPageSetup.Visible = $false
    $script:uPageRun.Visible = $true
    $script:uRunTitle.Text = '正在安装'
    $script:uRunTitle.ForeColor = $script:cText
    $script:uRunSub.Text = '正在把 Agent 测试版安装到  ' + $target
    $script:uLogBox.Text = ''
    $script:uBar.Value = 0
    $script:uRunStatus.Text = '准备中…'
    $script:uRunStatus.ForeColor = $script:cSub
    $script:uLogIndex = 0
    $script:uFail = ''
    $script:uOkMsg = ''
    $script:uStopped = $false
    Set-RunButtons 'running'

    $log = Join-Path $env:TEMP ('agent_install_' + [guid]::NewGuid().ToString('N').Substring(0, 8) + '.log')
    try { if (Test-Path -LiteralPath $log) { Remove-Item -LiteralPath $log -Force } } catch { }
    $script:uLogFile = $log

    $argList = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', ('"' + $script:SelfPath + '"'), '-NoUi', '-InstallDir', ('"' + $target + '"'), '-LogPath', ('"' + $log + '"'))
    if (-not $script:uWantedShortcuts) { $argList += '-NoShortcuts' }
    if (-not $script:uWantedStart) { $argList += '-NoStart' }
    $script:uProc = Start-Process -FilePath 'powershell.exe' -ArgumentList ($argList -join ' ') -WindowStyle Hidden -PassThru
    $script:uTimer.Start()
  }

  # 事件
  $btnRefresh.Add_Click({ try { Update-EnvUi } catch { } })
  $btnBrowse.Add_Click({
    $dlg = New-Object System.Windows.Forms.FolderBrowserDialog
    $dlg.Description = '选择安装目录（建议选一个空文件夹）'
    $dlg.ShowNewFolderButton = $true
    $cur = [string]$script:uDirBox.Text
    if ($cur -and (Test-Path -LiteralPath $cur)) { $dlg.SelectedPath = $cur }
    if ($dlg.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) {
      $picked = join-Path $dlg.SelectedPath 'AgentStudio'
      if (Test-Path -LiteralPath (Join-Path $dlg.SelectedPath 'backend\server.py')) { $picked = $dlg.SelectedPath }
      $script:uDirBox.Text = $picked
      try { Update-EnvUi } catch { }
    }
  })
  $lnkPy.Add_LinkClicked({ try { Start-Process 'https://www.python.org/downloads/windows/' } catch { } })
  $lnkNode.Add_LinkClicked({ try { Start-Process 'https://nodejs.org/' } catch { } })
  $script:uBtnInstall.Add_Click({ try { Start-InstallRun } catch { [System.Windows.Forms.MessageBox]::Show($_.Exception.Message, '安装', 'OK', 'Warning') | Out-Null } })
  $btnExit.Add_Click({ $script:uForm.Close() })
  $script:uBtnStop.Add_Click({
    if (-not $script:uProc -or $script:uProc.HasExited) { return }
    $r = [System.Windows.Forms.MessageBox]::Show('确定要停止安装吗？已写入的文件会保留，之后可以重新运行安装程序继续。', '停止安装', [System.Windows.Forms.MessageBoxButtons]::YesNo, [System.Windows.Forms.MessageBoxIcon]::Question)
    if ($r -ne [System.Windows.Forms.DialogResult]::Yes) { return }
    $script:uStopped = $true
    $script:uBtnStop.Enabled = $false
    $script:uRunStatus.Text = '正在停止…'
    try { & taskkill.exe /PID $script:uProc.Id /T /F 2>$null | Out-Null } catch { }
  })
  $script:uBtnRetry.Add_Click({ try { Start-InstallRun } catch { [System.Windows.Forms.MessageBox]::Show($_.Exception.Message, '安装', 'OK', 'Warning') | Out-Null } })
  $script:uBtnClose.Add_Click({ $script:uForm.Close() })
  $script:uBtnOpen.Add_Click({
    try { Start-Process -FilePath 'explorer.exe' -ArgumentList ('"' + $script:uWantedDir + '"') } catch { }
  })
  $script:uBtnLaunch.Add_Click({
    try {
      $exe = Join-Path $script:uWantedDir 'desktop\node_modules\electron\dist\electron.exe'
      if (Test-Path -LiteralPath $exe) {
        $env:ELECTRON_RUN_AS_NODE = $null
        Start-Process -FilePath $exe -ArgumentList ('"' + (Join-Path $script:uWantedDir 'desktop') + '"') | Out-Null
      } else {
        [System.Windows.Forms.MessageBox]::Show('还没有找到 Electron，安装可能没有完成，请点「重试」。', '无法启动', [System.Windows.Forms.MessageBoxButtons]::OK, [System.Windows.Forms.MessageBoxIcon]::Warning) | Out-Null
      }
    } catch { }
  })

  $form.Add_FormClosing({
    param($sender, $e)
    $p = $script:uProc
    if ($p -and -not $p.HasExited) {
      $r = [System.Windows.Forms.MessageBox]::Show('安装还在进行中，关闭窗口会停止安装。确定退出吗？', '退出安装', [System.Windows.Forms.MessageBoxButtons]::YesNo, [System.Windows.Forms.MessageBoxIcon]::Warning)
      if ($r -ne [System.Windows.Forms.DialogResult]::Yes) { $e.Cancel = $true; return }
      $script:uStopped = $true
      try { & taskkill.exe /PID $p.Id /T /F 2>$null | Out-Null } catch { }
    }
  })

  # 定时器：读日志 + 检测完成
  $script:uTimer = New-Object System.Windows.Forms.Timer
  $script:uTimer.Interval = 250
  $script:uTimer.Add_Tick({
    try {
      Read-NewLogLines
      $p = $script:uProc
      if (-not $p) { return }
      if (-not $p.HasExited) { return }
      $script:uTimer.Stop()
      Read-NewLogLines
      $code = $p.ExitCode
      if ($script:uStopped) {
        $script:uRunTitle.Text = '安装已停止'
        $script:uRunTitle.ForeColor = $script:cWarn
        $script:uRunStatus.Text = '已停止安装，文件保留在安装目录。'
        $script:uRunStatus.ForeColor = $script:cWarn
        $script:uRunSub.Text = '可以修复问题后点「重试」继续。'
        $script:uLogBox.AppendText("`r`n—— 已手动停止安装。`r`n")
        Set-RunButtons 'fail'
        return
      }
      if ($code -eq 0 -and -not $script:uFail) {
        $script:uBar.Value = 100
        $script:uRunTitle.Text = '安装完成'
        $script:uRunTitle.ForeColor = $script:cOk
        $script:uRunStatus.Text = '安装完成，一切就绪。'
        $script:uRunStatus.ForeColor = $script:cOk
        $script:uRunSub.Text = 'Agent 测试版 已安装到  ' + $script:uWantedDir
        Set-RunButtons 'success'
      } else {
        $detail = [string]$script:uFail
        if (-not $detail) { $detail = ('安装进程退出，错误码 {0}。' -f $code) }
        $script:uRunTitle.Text = '安装未完成'
        $script:uRunTitle.ForeColor = $script:cErr
        $script:uRunStatus.Text = '安装未完成，请查看上面的提示。'
        $script:uRunStatus.ForeColor = $script:cErr
        $script:uRunSub.Text = $detail
        $script:uLogBox.AppendText("`r`n—— 安装中断：$detail`r`n—— 修复上述问题后可点「重试」，或把这段日志截图发给开发者。`r`n")
        $script:uLogBox.SelectionStart = $script:uLogBox.TextLength
        $script:uLogBox.ScrollToCaret()
        Set-RunButtons 'fail'
      }
    } catch { }
  })

  if ($InstallDir) { $script:uDirBox.Text = $InstallDir }
  try { Update-EnvUi } catch { }
  [void]$form.ShowDialog()
  try { if ($script:uTimer) { $script:uTimer.Stop(); $script:uTimer.Dispose() } } catch { }
  try { $form.Dispose() } catch { }
  return $true
}

# ------------------------------------------------------------
#  入口
# ------------------------------------------------------------
try {
  if ($NoUi) {
    Invoke-InstallCore
    exit 0
  }
  $guiOk = $false
  try { $guiOk = Start-Wizard } catch { $guiOk = $false }
  if (-not $guiOk) {
    Invoke-ConsoleWizard
  }
  exit 0
} catch {
  $msg = [string]$_.Exception.Message
  Write-Log ('[x] ' + $msg)
  if ($script:LogFile) { Write-Log ('@@FAIL ' + $msg) }
  if (-not $NoUi) {
    try { Write-Host ''; Write-Host ('  安装未完成：' + $msg) } catch { }
    if (-not $NoPause) { try { Read-Host '  按回车关闭' | Out-Null } catch { } }
  }
  exit 1
}
