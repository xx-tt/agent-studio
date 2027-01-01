<template>
  <div class="layout">
    <aside class="sidebar" :style="{ width: sidebarWidth + 'px' }">
      <div class="brand">
        <div class="brand-mark">
          <BrandMark />
        </div>
        <div>
          <div class="brand-name">Agent 测试版</div>
          <div class="brand-sub">本地 Agent 工作台</div>
        </div>
      </div>
      <nav class="nav">
        <router-link v-for="item in visibleNav" :key="item.to" :to="item.to" class="nav-item" active-class="active">
          <AppIcon :name="item.icon" />
          <span>{{ item.label }}</span>
        </router-link>
      </nav>
      <div class="sidebar-sessions">
        <div class="session-panel-head">
          <span class="session-panel-title">会话列表</span>
          <button class="btn sm" :disabled="creating || sessionStreaming" @click="handleNewSession">＋ 新对话</button>
        </div>
        <div v-if="sessions.length > 6" class="session-search">
          <input v-model="sessionQuery" placeholder="按标题搜索对话" aria-label="按标题搜索对话" />
        </div>
        <div v-if="sessions.length === 0" class="empty-tip">还没有对话，点上方“新对话”开始。</div>
        <div v-else-if="filteredSessions.length === 0" class="empty-tip">没有匹配「{{ sessionQuery }}」的对话。</div>
        <div class="session-list">
          <div
            v-for="s in filteredSessions"
            :key="s.id"
            class="session-item"
            :class="{ active: s.id === currentId }"
            @click="pickSession(s.id)"
          >
            <div class="session-main">
              <input
                v-if="renamingId === s.id"
                v-model="renameText"
                class="session-rename-input"
                maxlength="80"
                @click.stop
                @keydown.enter.prevent="commitRename(s)"
                @keydown.esc.prevent="cancelRename"
                @blur="commitRename(s)"
              />
              <span v-else class="session-title" title="双击重命名" @dblclick.stop="startRename(s)">{{ s.title }}</span>
              <span class="session-time">{{ formatTime(s.updated_at || s.created_at) }}</span>
            </div>
            <button class="icon-btn" title="重命名对话" aria-label="重命名对话" @click.stop="startRename(s)"><AppIcon name="edit" :stroke-width="1.9" /></button>
            <button class="icon-btn" title="删除对话" aria-label="删除对话" @click.stop="removeSession(s)"><AppIcon name="close" :stroke-width="2" /></button>
          </div>
        </div>
      </div>
      <div class="sidebar-foot">
        <button class="mode-btn" :title="isNovice ? '切到进阶模式，显示更多设置' : '切到新手模式，隐藏高级项'" @click="toggleMode">
          {{ isNovice ? '新手模式' : '进阶模式' }}
        </button>
        <span>v0.6.0 · 数据存本机</span>
        <button class="theme-toggle" :title="theme === 'dark' ? '切到浅色' : '切到深色'" @click="toggleTheme">
          <transition name="theme-ico" mode="out-in">
            <AppIcon :key="theme" :name="theme === 'dark' ? 'sun' : 'moon'" />
          </transition>
        </button>
      </div>
    </aside>
    <ResizeHandle
      side="left"
      :width="sidebarWidth"
      :min="200"
      :max="360"
      :default-width="264"
      label="导航栏宽度"
      @update:width="setSidebarWidth"
      @dragend="saveSidebarWidth"
      @reset="resetSidebarWidth"
    />
    <main class="content">
      <router-view v-slot="{ Component }">
        <transition name="fade" mode="out-in">
          <component :is="Component" />
        </transition>
      </router-view>
    </main>
    <ConfirmDialog />
    <AssistantDock />
    <OnboardingDialog />
  </div>
</template>

<script setup>
import { ref, computed, onMounted, watch, nextTick } from 'vue'
import { useRouter } from 'vue-router'
import { api } from './api/client'
import AppIcon from './components/AppIcon.vue'
import BrandMark from './components/BrandMark.vue'
import ConfirmDialog from './components/ConfirmDialog.vue'
import ResizeHandle from './components/ResizeHandle.vue'
import AssistantDock from './components/AssistantDock.vue'
import OnboardingDialog from './components/OnboardingDialog.vue'
import { usePanelWidth } from './utils/layoutPrefs'
import { appMode, isNovice, setAppMode } from './utils/appMode'
import { onboardingOpen, uiNavigate } from './utils/setupBus'
import {
  sessions, currentId, creating, sessionQuery, renamingId, renameText,
  sessionStreaming, filteredSessions, lastError,
  loadSessions, selectSession, newSession,
  startRename, cancelRename, commitRename, removeSession
} from './utils/sessionStore'

const router = useRouter()

// 应用助手定位界面：跳转路由 → 滚动到目标区块 → 金色脉冲高亮
watch(uiNavigate, async (req) => {
  if (!req) return
  try {
    if (router.currentRoute.value.path !== req.route) {
      await router.push(req.route)
    }
    await nextTick()
    setTimeout(() => {
      const el = req.anchor
        ? document.querySelector(`[data-anchor="${req.anchor}"]`)
        : document.querySelector('.page-head') || document.querySelector('.page')
      if (!el) return
      if (el.closest('.advanced-only') && isNovice.value) {
        setAppMode('advanced')
      }
      el.scrollIntoView({ behavior: 'smooth', block: 'center' })
      el.classList.remove('ui-spotlight')
      void el.offsetWidth
      el.classList.add('ui-spotlight')
      setTimeout(() => el.classList.remove('ui-spotlight'), 2600)
    }, 120)
  } catch (e) {
    /* ignore */
  }
})

// 左侧导航栏宽度可拖动调节，自动记住
const {
  width: sidebarWidth,
  setWidth: setSidebarWidth,
  save: saveSidebarWidth,
  reset: resetSidebarWidth
} = usePanelWidth('sidebar', { fallback: 264, min: 200, max: 360 })

const navAll = [
  { to: '/chat', label: '对话', icon: 'chat' },
  { to: '/workspace', label: '工作区', icon: 'folder' },
  { to: '/knowledge', label: '知识库', icon: 'knowledge' },
  { to: '/workflows', label: '工作流', icon: 'workflow' },
  { to: '/skills', label: '技能', icon: 'brain' },
  { to: '/tools', label: '工具', icon: 'tools' },
  { to: '/settings', label: '设置', icon: 'settings' },
  { to: '/audit', label: '审计', icon: 'shield', advanced: true }
]
const visibleNav = computed(() => navAll.filter((n) => !n.advanced || !isNovice.value))

function toggleMode() {
  setAppMode(isNovice.value ? 'advanced' : 'novice')
}

const theme = ref('light')

function applyTheme(value) {
  theme.value = value
  document.documentElement.dataset.theme = value
  try {
    localStorage.setItem('agent-theme', value)
  } catch (e) {
    /* ignore */
  }
}

function toggleTheme() {
  applyTheme(theme.value === 'dark' ? 'light' : 'dark')
}

watch(appMode, (v) => {
  document.documentElement.dataset.mode = v
}, { immediate: true })

watch(lastError, (msg) => {
  if (msg) {
    console.warn('[sessions]', msg)
    lastError.value = ''
  }
})

function formatTime(ts) {
  if (!ts) return ''
  const d = new Date(ts)
  if (Number.isNaN(d.getTime())) return ''
  const now = new Date()
  const sameDay = d.toDateString() === now.toDateString()
  const hh = String(d.getHours()).padStart(2, '0')
  const mm = String(d.getMinutes()).padStart(2, '0')
  return sameDay ? `${hh}:${mm}` : `${d.getMonth() + 1}/${d.getDate()}`
}

async function pickSession(id) {
  if (router.currentRoute.value.path !== '/chat') await router.push('/chat')
  await selectSession(id)
}

async function handleNewSession() {
  if (router.currentRoute.value.path !== '/chat') await router.push('/chat')
  await newSession()
}

onMounted(async () => {
  loadSessions(false).catch(() => {})
  let saved = ''
  try {
    saved = localStorage.getItem('agent-theme') || ''
  } catch (e) {
    /* ignore */
  }
  const prefersDark = window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches
  applyTheme(saved || (prefersDark ? 'dark' : 'light'))

  let skipped = false
  try {
    skipped = localStorage.getItem('agent-onboarding-skipped') === '1'
  } catch (e) {
    /* ignore */
  }
  if (!skipped) {
    try {
      const st = await api.get('/setup/status')
      if (!st.onboarding_done) onboardingOpen.value = true
    } catch (e) {
      /* ignore */
    }
  }
})
</script>
