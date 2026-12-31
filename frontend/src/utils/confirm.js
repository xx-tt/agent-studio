import { reactive } from 'vue'

/**
 * 应用内统一确认弹窗（替代 window.confirm）。
 * 用法：const ok = await confirmDialog({ title: '删除', message: '确定删除？', danger: true })
 */
export const confirmState = reactive({
  open: false,
  title: '',
  message: '',
  confirmText: '确定',
  cancelText: '取消',
  danger: false,
  resolve: null
})

export function confirmDialog(options = {}) {
  const opts = typeof options === 'string' ? { message: options } : options
  return new Promise((resolve) => {
    // 如果上一个确认框还没关闭，先按取消处理，避免悬空 Promise
    if (confirmState.resolve) confirmState.resolve(false)
    Object.assign(confirmState, {
      open: true,
      title: opts.title || '请确认',
      message: opts.message || '',
      confirmText: opts.confirmText || '确定',
      cancelText: opts.cancelText || '取消',
      danger: !!opts.danger,
      resolve
    })
  })
}

export function settleConfirm(ok) {
  const resolve = confirmState.resolve
  confirmState.open = false
  confirmState.resolve = null
  if (resolve) resolve(!!ok)
}
