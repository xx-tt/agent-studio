// 启动诊断日志：双击快捷方式时没有控制台，窗口出现前的失败也得留住痕迹
const launchDiag = (() => {
  try {
    const fs0 = require('node:fs')
    const path0 = require('node:path')
    let dir = path0.join(__dirname, '..', 'data', 'logs')
    try {
      fs0.mkdirSync(dir, { recursive: true })
    } catch (e) {
      dir = require('node:os').tmpdir()
    }
    const file = path0.join(dir, 'desktop-launch.log')
    try {
      if (fs0.statSync(file).size > 512 * 1024) fs0.writeFileSync(file, '')
    } catch (e) {
      /* 文件不存在则忽略 */
    }
    return (msg) => {
      try {
        fs0.appendFileSync(file, `[${new Date().toISOString()}] ${msg}\n`)
      } catch (e) {
        /* 落盘失败不影响启动 */
      }
    }
  } catch (e) {
    return () => {}
  }
})()

launchDiag(
  `--- 启动 pid=${process.pid} argv=${JSON.stringify(process.argv)} cwd=${process.cwd()} execPath=${process.execPath} electron=${process.versions.electron} runAsNode=${process.env.ELECTRON_RUN_AS_NODE || ''} ---`
)
process.on('uncaughtException', (err) => launchDiag('uncaughtException: ' + ((err && err.stack) || err)))
process.on('unhandledRejection', (err) => launchDiag('unhandledRejection: ' + ((err && err.stack) || err)))
process.on('exit', (code) => launchDiag(`exit code=${code}`))

// 有些环境（外部启动器 / 某些编辑器 / 全局环境变量）会把 ELECTRON_RUN_AS_NODE 设为 1，
// 此时 electron.exe 会以纯 Node 模式运行，require('electron') 只剩一个路径字符串，
// 桌面快捷方式双击就会闪退且没有任何提示。这里提前识别并用「干净环境」把自己重新拉起来。
if (process.env.ELECTRON_RUN_AS_NODE && process.versions && process.versions.electron && !require('electron').app) {
  const { spawn: respawn } = require('node:child_process')
  const cleanEnv = { ...process.env }
  delete cleanEnv.ELECTRON_RUN_AS_NODE
  launchDiag('检测到 ELECTRON_RUN_AS_NODE，重新以桌面模式拉起自身')
  respawn(process.execPath, process.argv.slice(1), { env: cleanEnv, detached: true, stdio: 'ignore', windowsHide: false }).unref()
  process.exit(0)
}

const { app, BrowserWindow, Menu, dialog, ipcMain, shell, session, nativeTheme, desktopCapturer, screen } = require('electron')
const { spawn } = require('node:child_process')
const path = require('node:path')
const fs = require('node:fs')
const http = require('node:http')
const net = require('node:net')
const crypto = require('node:crypto')

// 便携原则：Electron 自身的用户数据（缓存 / localStorage / 偏好 / 会话状态）也收进应用根目录，
// 不再写 %APPDATA%\agent-studio-desktop（必须在 app ready 之前调用 setPath）
function portableUserDataDir() {
  const root = app.isPackaged ? path.dirname(app.getPath('exe')) : path.join(__dirname, '..')
  return path.join(root, 'electron-data')
}
try {
  const userDataDir = portableUserDataDir()
  fs.mkdirSync(userDataDir, { recursive: true })
  app.setPath('userData', userDataDir)
  app.setPath('sessionData', userDataDir)
} catch (err) {
  console.error('[portable] relocate userData failed:', err)
}

let backendProc = null
let mainWindow = null
let backendExit = null

function getFreePort() {
  return new Promise((resolve, reject) => {
    const srv = net.createServer()
    srv.unref()
    srv.on('error', reject)
    srv.listen(0, '127.0.0.1', () => {
      const { port } = srv.address()
      srv.close(() => resolve(port))
    })
  })
}

function checkHealth(port, token) {
  return new Promise((resolve) => {
    const req = http.get(
      {
        host: '127.0.0.1',
        port,
        path: '/api/health',
        timeout: 1500,
        headers: token ? { 'X-Local-Token': token } : {}
      },
      (res) => {
        res.resume()
        resolve(res.statusCode === 200)
      }
    )
    req.on('error', () => resolve(false))
    req.on('timeout', () => {
      req.destroy()
      resolve(false)
    })
  })
}

async function waitForHealth(port, token, timeoutMs) {
  const start = Date.now()
  while (Date.now() - start < timeoutMs) {
    if (await checkHealth(port, token)) return true
    // 后端进程已经退出（例如依赖缺失 / 端口冲突 / 启动报错），不必再苦等 30 秒超时
    if (backendExit) return false
    await new Promise((r) => setTimeout(r, 350))
  }
  return false
}

function resolveBackendCommand(port) {
  if (app.isPackaged) {
    const exe = path.join(process.resourcesPath, 'backend', 'server.exe')
    return { cmd: exe, args: ['--port', String(port)], cwd: path.dirname(exe) }
  }
  const backendDir = path.join(__dirname, '..', 'backend')
  const venvPy = path.join(backendDir, '.venv', 'Scripts', 'python.exe')
  const cmd = process.env.AGENT_PYTHON || (fs.existsSync(venvPy) ? venvPy : 'python')
  return { cmd, args: ['server.py', '--port', String(port)], cwd: backendDir }
}

// 便携根目录：打包版是 exe 所在目录；开发/便携版是 desktop 的上一级（安装目录）
function resolveRootDir() {
  if (app.isPackaged) return path.dirname(app.getPath('exe'))
  return path.join(app.getAppPath(), '..')
}

function startBackend(port, token, dataDir) {
  const { cmd, args, cwd } = resolveBackendCommand(port)
  const env = {
    ...process.env,
    AGENT_LAUNCH_TOKEN: token,
    AGENT_DATA_DIR: dataDir,
    PYTHONUNBUFFERED: '1'
  }
  backendExit = null
  launchDiag(`启动后端: ${cmd} ${args.join(' ')} (cwd=${cwd})`)
  backendProc = spawn(cmd, args, { cwd, env, windowsHide: true, stdio: 'pipe' })
  backendProc.on('exit', (code, signal) => {
    console.log('[backend] exited with code', code)
    launchDiag(`后端退出 code=${code} signal=${signal}`)
    backendExit = { code, signal }
    backendProc = null
  })
  if (backendProc.stdout) {
    backendProc.stdout.on('data', (d) => process.stdout.write(`[backend] ${d}`))
  }
  if (backendProc.stderr) {
    backendProc.stderr.on('data', (d) => process.stderr.write(`[backend] ${d}`))
  }
  backendProc.on('error', (err) => {
    console.error('[backend] spawn failed:', err)
    launchDiag('后端启动失败: ' + ((err && err.message) || err))
    backendExit = { code: -1, signal: String((err && err.message) || err) }
  })
}

function stopBackend() {
  if (!backendProc || !backendProc.pid) return
  try {
    if (process.platform === 'win32') {
      spawn('taskkill', ['/pid', String(backendProc.pid), '/T', '/F'], { windowsHide: true })
    } else {
      backendProc.kill('SIGTERM')
    }
  } catch (e) {
    /* ignore */
  }
  backendProc = null
}

// 去掉原生菜单栏（File / Edit / View…）后，编辑类快捷键不会自动生效，
// 这里在渲染前拦截按键，把常用的编辑动作转发给页面。
function bindEditingShortcuts(win) {
  win.webContents.on('before-input-event', (event, input) => {
    if (input.type !== 'keyDown') return
    const wc = win.webContents
    const key = (input.key || '').toLowerCase()
    const ctrl = input.control || input.meta
    const dev = !app.isPackaged

    if (dev && key === 'f12') {
      event.preventDefault()
      wc.toggleDevTools()
      return
    }
    if (dev && ctrl && input.shift && key === 'i') {
      event.preventDefault()
      wc.toggleDevTools()
      return
    }
    if (dev && key === 'f5') {
      event.preventDefault()
      wc.reload()
      return
    }
    if (ctrl && input.shift && key === 'z') {
      event.preventDefault()
      wc.redo()
      return
    }
    if (input.shift && key === 'insert') {
      event.preventDefault()
      wc.paste()
      return
    }
    if (!ctrl || input.alt) return
    const map = {
      c: () => wc.copy(),
      v: () => wc.paste(),
      x: () => wc.cut(),
      a: () => wc.selectAll(),
      z: () => wc.undo(),
      y: () => wc.redo()
    }
    if (map[key]) {
      event.preventDefault()
      map[key]()
    }
  })
}

function createWindow(port, token) {
  const iconPath = path.join(__dirname, 'assets', process.platform === 'win32' ? 'icon.ico' : 'icon.png')
  mainWindow = new BrowserWindow({
    width: 1280,
    height: 820,
    minWidth: 1000,
    minHeight: 640,
    title: 'Agent 测试版',
    icon: fs.existsSync(iconPath) ? iconPath : undefined,
    // 跟随系统深浅色，避免深色主题用户启动瞬间闪白
    backgroundColor: nativeTheme.shouldUseDarkColors ? '#131114' : '#f6f5f2',
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: false,
      additionalArguments: [`--agent-token=${token}`, `--agent-port=${port}`]
    }
  })
  bindEditingShortcuts(mainWindow)
  mainWindow.loadURL(`http://127.0.0.1:${port}/`)
  // 聊天里的外链一律用系统浏览器打开，不在应用内跳转
  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    if (/^https?:\/\//i.test(url)) shell.openExternal(url)
    return { action: 'deny' }
  })
  mainWindow.webContents.on('will-navigate', (event, url) => {
    if (!url.startsWith(`http://127.0.0.1:${port}`)) {
      event.preventDefault()
      if (/^https?:\/\//i.test(url)) shell.openExternal(url)
    }
  })
  mainWindow.on('closed', () => {
    mainWindow = null
  })
}

ipcMain.handle('show-item', (_event, p) => {
  if (typeof p !== 'string' || !p || !path.isAbsolute(p)) return false
  const full = path.resolve(p)
  // 只允许定位应用根目录（数据/下载/工作区）内的文件，避免被用来探测任意系统路径
  const rootDir = path.resolve(resolveRootDir())
  if (full !== rootDir && !full.startsWith(rootDir + path.sep)) return false
  if (fs.existsSync(full)) {
    shell.showItemInFolder(full)
    return true
  }
  return false
})

ipcMain.handle('open-file', async (_event, p) => {
  if (typeof p !== 'string' || !p || !path.isAbsolute(p)) return false
  const full = path.resolve(p)
  // 只允许打开应用根目录（数据/下载/工作区）内的文件，避免被用来探测任意系统路径
  const rootDir = path.resolve(resolveRootDir())
  if (full !== rootDir && !full.startsWith(rootDir + path.sep)) return false
  if (!fs.existsSync(full) || fs.statSync(full).isDirectory()) return false
  const err = await shell.openPath(full)
  return !err
})

ipcMain.handle('open-external', (_event, url) => {
  if (/^https?:\/\//i.test(url)) {
    shell.openExternal(url)
    return true
  }
  return false
})

// 输入框「截屏」：先隐藏本窗口再抓取屏幕/窗口缩略图，避免把应用自己截进去
ipcMain.handle('screen-sources', async () => {
  const win = mainWindow
  const wasVisible = !!(win && !win.isDestroyed() && win.isVisible())
  try {
    if (wasVisible) win.hide()
    await new Promise((r) => setTimeout(r, 260))
    const display = screen.getPrimaryDisplay()
    const baseW = Math.round(display.size.width * (display.scaleFactor || 1))
    const baseH = Math.round(display.size.height * (display.scaleFactor || 1))
    const w = Math.min(Math.max(baseW, 1280), 2560)
    const h = Math.max(1, Math.round((w * baseH) / Math.max(1, baseW)))
    const sources = await desktopCapturer.getSources({
      types: ['screen', 'window'],
      thumbnailSize: { width: w, height: h },
      fetchWindowIcons: false
    })
    const ownTitle = win && !win.isDestroyed() ? (win.getTitle() || '') : ''
    return sources
      .filter((s) => s.thumbnail && !s.thumbnail.isEmpty())
      .filter((s) => !ownTitle || s.name !== ownTitle)
      .filter((s) => !String(s.id).startsWith('window:') || s.name)
      .slice(0, 24)
      .map((s) => ({
        id: s.id,
        name: s.name || '未命名窗口',
        kind: String(s.id).startsWith('screen') ? 'screen' : 'window',
        thumbnail: s.thumbnail.toDataURL()
      }))
  } catch (e) {
    return []
  } finally {
    if (wasVisible && win && !win.isDestroyed()) {
      win.show()
      win.focus()
    }
  }
})

const gotLock = app.requestSingleInstanceLock()
if (!gotLock) {
  launchDiag('单实例锁被已有实例占用，本次启动直接退出')
  app.quit()
} else {
  app.on('second-instance', () => {
    launchDiag('收到第二个实例的唤醒请求')
    if (mainWindow) {
      if (mainWindow.isMinimized()) mainWindow.restore()
      mainWindow.focus()
    }
  })

  app.whenReady().then(async () => {
    // 整套界面自绘导航，不需要系统默认的 File / Edit / View 菜单
    Menu.setApplicationMenu(null)
    if (process.platform === 'win32') app.setAppUserModelId('com.agentstudio.desktop')
    const token = crypto.randomBytes(24).toString('hex')
    const port = await getFreePort()
    launchDiag(`应用就绪，随机端口=${port}`)
    // 便携：所有数据、下载、产物都放在应用根目录内（不再写 %APPDATA%）
    const rootDir = resolveRootDir()
    launchDiag(`根目录=${rootDir}`)
    const dataDir = path.join(rootDir, 'data')
    const downloadDir = path.join(rootDir, 'downloads')
    fs.mkdirSync(dataDir, { recursive: true })
    fs.mkdirSync(downloadDir, { recursive: true })
    try {
      session.defaultSession.setDownloadPath(downloadDir)
    } catch (e) {
      console.error('[downloads] setDownloadPath failed:', e)
    }

    startBackend(port, token, dataDir)
    const ok = await waitForHealth(port, token, 30000)
    if (!ok) {
      const detail = backendExit
        ? `后端进程启动后退出（code=${backendExit.code}${backendExit.signal ? `，${backendExit.signal}` : ''}）。`
        : `本地后端在 30 秒内没有就绪（端口 ${port}）。`
      launchDiag(`启动失败：${detail}`)
      dialog.showErrorBox(
        '启动失败',
        `${detail}\n开发模式请确认已运行过「一键安装.bat」安装依赖；打包后请检查 backend/server.exe 是否存在。`
      )
      app.quit()
      return
    }
    launchDiag('后端健康检查通过，创建窗口')
    createWindow(port, token)
  })

  app.on('before-quit', () => stopBackend())
  app.on('window-all-closed', () => {
    stopBackend()
    if (process.platform !== 'darwin') app.quit()
  })
}
