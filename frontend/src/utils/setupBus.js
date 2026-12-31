import { ref } from 'vue'

export const onboardingOpen = ref(false)
export const assistantOpen = ref(false)

// 助手请求定位界面：{ route, anchor, label, nonce }
export const uiNavigate = ref(null)
// 助手改动数据后的刷新通知：{ what, nonce }
export const uiRefresh = ref(null)
// 文件侧栏请求把已有文件附到聊天输入框：{ path, name, size, nonce }
export const uiAttachFile = ref(null)

let nonce = 0

export function openOnboarding() {
  onboardingOpen.value = true
}

export function openAssistant() {
  assistantOpen.value = true
}

export function emitNavigate(route, anchor, label) {
  if (!route) return
  nonce += 1
  uiNavigate.value = { route, anchor: anchor || '', label: label || '', nonce }
}

export function emitRefresh(what) {
  if (!what) return
  nonce += 1
  uiRefresh.value = { what, nonce }
}

export function emitAttachFile(file) {
  if (!file || !file.path) return
  nonce += 1
  uiAttachFile.value = { ...file, nonce }
}
