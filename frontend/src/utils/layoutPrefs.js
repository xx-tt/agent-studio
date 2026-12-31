import { ref, onMounted, onBeforeUnmount } from 'vue'

/**
 * 面板宽度偏好：统一存到 localStorage（键前缀 agent-layout:），按面板/页面各自独立记忆。
 * 宽度单位 px，读写时都会收敛到 [min, max] 合法区间，避免脏数据或窗口变小后面板消失。
 */

const PREFIX = 'agent-layout:'

export function clampWidth(value, min, max) {
  const rawMax = typeof max === 'function' ? max() : max
  const upper = Math.max(min, Number(rawMax) || min)
  const n = Number(value)
  if (!Number.isFinite(n)) return Math.round(min)
  return Math.round(Math.min(Math.max(n, min), upper))
}

export function loadWidth(key, fallback, min, max) {
  let raw = null
  try {
    raw = localStorage.getItem(PREFIX + key)
  } catch (e) {
    /* localStorage 不可用时退回默认值 */
  }
  if (raw === null || raw === '') return clampWidth(fallback, min, max)
  const n = Number(raw)
  if (!Number.isFinite(n) || n <= 0) return clampWidth(fallback, min, max)
  return clampWidth(n, min, max)
}

export function saveWidth(key, value) {
  try {
    localStorage.setItem(PREFIX + key, String(Math.round(value)))
  } catch (e) {
    /* ignore */
  }
}

export function clearWidth(key) {
  try {
    localStorage.removeItem(PREFIX + key)
  } catch (e) {
    /* ignore */
  }
}

/**
 * 可拖拽面板宽度：自动恢复上次宽度、窗口变化时收敛、拖动结束保存、双击/重置恢复默认。
 */
export function usePanelWidth(key, { fallback, min, max }) {
  const width = ref(loadWidth(key, fallback, min, max))

  function setWidth(value) {
    width.value = clampWidth(value, min, max)
  }

  function save() {
    saveWidth(key, width.value)
  }

  function reset() {
    width.value = clampWidth(fallback, min, max)
    clearWidth(key)
  }

  function onWindowResize() {
    width.value = clampWidth(width.value, min, max)
  }

  onMounted(() => {
    window.addEventListener('resize', onWindowResize)
  })
  onBeforeUnmount(() => {
    window.removeEventListener('resize', onWindowResize)
  })

  return { width, setWidth, save, reset }
}
