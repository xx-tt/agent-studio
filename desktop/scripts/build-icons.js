// 由 desktop/assets/icon.svg 生成各尺寸 PNG 与 Windows 用的 icon.ico
// 用法（需正常 Electron 模式）：npx electron scripts/build-icons.js
const { app, BrowserWindow } = require('electron')
const fs = require('node:fs')
const path = require('node:path')

const ASSETS = path.join(__dirname, '..', 'assets')
const SVG = fs.readFileSync(path.join(ASSETS, 'icon.svg'), 'utf8')
const SIZES = [16, 24, 32, 48, 64, 128, 256, 512]

const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

function buildIco(pngBySize) {
  // 只把 <=256 的尺寸打进 ico；每个条目直接存 PNG 数据（Vista+ 支持）
  const entries = SIZES.filter((s) => s <= 256 && pngBySize[s]).map((s) => ({ size: s, data: pngBySize[s] }))
  const header = Buffer.alloc(6)
  header.writeUInt16LE(0, 0) // reserved
  header.writeUInt16LE(1, 2) // type = icon
  header.writeUInt16LE(entries.length, 4)

  const dir = Buffer.alloc(16 * entries.length)
  let offset = 6 + dir.length
  entries.forEach((e, i) => {
    const base = i * 16
    dir.writeUInt8(e.size >= 256 ? 0 : e.size, base) // width（256 记 0）
    dir.writeUInt8(e.size >= 256 ? 0 : e.size, base + 1) // height
    dir.writeUInt8(0, base + 2) // palette
    dir.writeUInt8(0, base + 3) // reserved
    dir.writeUInt16LE(1, base + 4) // color planes
    dir.writeUInt16LE(32, base + 6) // bits per pixel
    dir.writeUInt32LE(e.data.length, base + 8)
    dir.writeUInt32LE(offset, base + 12)
    offset += e.data.length
  })
  return Buffer.concat([header, dir, ...entries.map((e) => e.data)])
}

async function main() {
  const win = new BrowserWindow({ width: 64, height: 64, show: false, webPreferences: { offscreen: true } })
  await win.loadURL('data:text/html;charset=utf-8,' + encodeURIComponent('<!doctype html><body></body>'))
  await sleep(200)

  const pngBySize = {}
  for (const size of SIZES) {
    const dataUrl = await win.webContents.executeJavaScript(`(async () => {
      const svg = ${JSON.stringify(SVG)}
      const img = new Image()
      img.src = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(svg)
      await img.decode()
      const hi = document.createElement('canvas')
      hi.width = hi.height = ${size} * 2
      const hctx = hi.getContext('2d')
      hctx.imageSmoothingQuality = 'high'
      hctx.drawImage(img, 0, 0, hi.width, hi.height)
      const out = document.createElement('canvas')
      out.width = out.height = ${size}
      const ctx = out.getContext('2d')
      ctx.imageSmoothingQuality = 'high'
      ctx.drawImage(hi, 0, 0, ${size}, ${size})
      return out.toDataURL('image/png')
    })()`)
    pngBySize[size] = Buffer.from(dataUrl.split(',')[1], 'base64')
    if (size >= 64) fs.writeFileSync(path.join(ASSETS, `icon-${size}.png`), pngBySize[size])
  }
  fs.writeFileSync(path.join(ASSETS, 'icon.png'), pngBySize[512])
  fs.writeFileSync(path.join(ASSETS, 'icon.ico'), buildIco(pngBySize))
  console.log('icons written:', Object.keys(pngBySize).join(','))
  app.quit()
}

app.commandLine.appendSwitch('disable-gpu')
app.whenReady().then(main).catch((e) => {
  console.error(e)
  app.exit(1)
})
