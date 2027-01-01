const { contextBridge, ipcRenderer } = require('electron')

function argValue(prefix) {
  const hit = process.argv.find((a) => a.startsWith(prefix))
  return hit ? hit.slice(prefix.length) : ''
}

contextBridge.exposeInMainWorld('agentRuntime', {
  token: argValue('--agent-token='),
  port: argValue('--agent-port='),
  platform: process.platform,
  openExternal: (url) => ipcRenderer.invoke('open-external', String(url || '')),
  showItem: (p) => ipcRenderer.invoke('show-item', String(p || '')),
  openFile: (p) => ipcRenderer.invoke('open-file', String(p || '')),
  screenSources: () => ipcRenderer.invoke('screen-sources')
})
