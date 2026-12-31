import { computed, ref } from 'vue'

const KEY = 'agent-mode'

function load() {
  try {
    return localStorage.getItem(KEY) === 'advanced' ? 'advanced' : 'novice'
  } catch (e) {
    return 'novice'
  }
}

export const appMode = ref(load())
export const isNovice = computed(() => appMode.value === 'novice')

export function setAppMode(value) {
  appMode.value = value === 'advanced' ? 'advanced' : 'novice'
  try {
    localStorage.setItem(KEY, appMode.value)
  } catch (e) {
    /* ignore */
  }
  if (typeof document !== 'undefined') document.documentElement.dataset.mode = appMode.value
}
