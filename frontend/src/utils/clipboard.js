// 统一的剪贴板写入：优先 navigator.clipboard，失败时退回隐藏 textarea + execCommand
export async function copyText(text) {
  const value = String(text == null ? '' : text)
  try {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(value)
      return true
    }
  } catch (e) {
    /* 某些环境（非安全上下文 / 无权限）会失败，走兜底 */
  }
  try {
    const ta = document.createElement('textarea')
    ta.value = value
    ta.setAttribute('readonly', '')
    ta.style.position = 'fixed'
    ta.style.top = '-1000px'
    ta.style.opacity = '0'
    document.body.appendChild(ta)
    ta.select()
    const ok = document.execCommand('copy')
    document.body.removeChild(ta)
    return ok
  } catch (e2) {
    return false
  }
}
