// 全局会话列表状态：左侧导航栏与对话页共用，切换页面时会话列表常驻可见
import { computed, ref } from 'vue'
import { api } from '../api/client'
import { confirmDialog } from './confirm'

export const sessions = ref([])
export const currentId = ref('')
export const creating = ref(false)
export const sessionQuery = ref('')
export const renamingId = ref('')
export const renameText = ref('')
export const sessionStreaming = ref(false)
export const lastError = ref('')

export const filteredSessions = computed(() => {
  const q = sessionQuery.value.trim().toLowerCase()
  if (!q) return sessions.value
  return sessions.value.filter((s) => (s.title || '').toLowerCase().includes(q))
})

const selectHandlers = new Set()
const createHandlers = new Set()
const removeHandlers = new Set()

export function onSessionSelect(fn) {
  selectHandlers.add(fn)
  return () => selectHandlers.delete(fn)
}
export function onSessionCreate(fn) {
  createHandlers.add(fn)
  return () => createHandlers.delete(fn)
}
export function onSessionRemove(fn) {
  removeHandlers.add(fn)
  return () => removeHandlers.delete(fn)
}

export async function loadSessions(selectFirst = true) {
  sessions.value = await api.get('/sessions')
  if (!currentId.value && sessions.value.length && selectFirst) {
    await selectSession(sessions.value[0].id)
  }
}

export async function selectSession(id) {
  if (sessionStreaming.value || !id) return
  const changed = currentId.value !== id
  currentId.value = id
  if (changed) {
    for (const fn of selectHandlers) await fn(id)
  }
}

export async function newSession() {
  if (sessionStreaming.value) return
  creating.value = true
  lastError.value = ''
  try {
    const s = await api.post('/sessions', {})
    sessions.value.unshift(s)
    currentId.value = s.id
    for (const fn of createHandlers) await fn(s)
    return s
  } catch (e) {
    lastError.value = e.message || String(e)
    return null
  } finally {
    creating.value = false
  }
}

export function startRename(s) {
  if (renamingId.value) return
  renamingId.value = s.id
  renameText.value = s.title || ''
  setTimeout(() => {
    const el = document.querySelector('.session-rename-input')
    if (el) {
      el.focus()
      el.select()
    }
  }, 0)
}

export function cancelRename() {
  renamingId.value = ''
  renameText.value = ''
}

export async function commitRename(s) {
  if (renamingId.value !== s.id) return
  const title = renameText.value.trim().slice(0, 80)
  renamingId.value = ''
  if (!title || title === s.title) return
  const prev = s.title
  s.title = title
  try {
    const updated = await api.patch(`/sessions/${s.id}`, { title })
    Object.assign(s, updated)
  } catch (e) {
    s.title = prev
    lastError.value = `重命名失败：${e.message || e}`
  }
}

export async function removeSession(s) {
  if (sessionStreaming.value) return
  const ok = await confirmDialog({
    title: '删除对话',
    message: `确定删除对话「${s.title}」？\n对话消息、任务记忆与压缩存档都会一并删除，无法恢复。`,
    confirmText: '删除',
    danger: true
  })
  if (!ok) return
  const id = s.id
  try {
    await api.del(`/sessions/${id}`)
  } catch (e) {
    lastError.value = e.message || String(e)
    return
  }
  sessions.value = sessions.value.filter((x) => x.id !== id)
  for (const fn of removeHandlers) await fn(id)
  if (currentId.value === id) {
    currentId.value = ''
    if (sessions.value.length) {
      await selectSession(sessions.value[0].id)
    } else {
      for (const fn of selectHandlers) await fn('')
    }
  }
}
