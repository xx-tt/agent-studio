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
        <router-link v-for="item in nav" :key="item.to" :to="item.to" class="nav-item" active-class="active">
          <AppIcon :name="item.icon" />
          <span>{{ item.label }}</span>
        </router-link>
      </nav>
      <div class="sidebar-foot">
        <span>v0.5.0 · 数据存本机</span>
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
      :min="176"
      :max="340"
      :default-width="224"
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
  </div>
</template>

<script setup>
import { ref, onMounted } from 'vue'
import AppIcon from './components/AppIcon.vue'
import BrandMark from './components/BrandMark.vue'
import ConfirmDialog from './components/ConfirmDialog.vue'
import ResizeHandle from './components/ResizeHandle.vue'
import { usePanelWidth } from './utils/layoutPrefs'

// 左侧导航栏宽度可拖动调节，自动记住
const {
  width: sidebarWidth,
  setWidth: setSidebarWidth,
  save: saveSidebarWidth,
  reset: resetSidebarWidth
} = usePanelWidth('sidebar', { fallback: 224, min: 176, max: 340 })

const nav = [
  { to: '/chat', label: '对话', icon: 'chat' },
  { to: '/workspace', label: '工作区', icon: 'folder' },
  { to: '/knowledge', label: '知识库', icon: 'knowledge' },
  { to: '/workflows', label: '工作流', icon: 'workflow' },
  { to: '/skills', label: '技能', icon: 'brain' },
  { to: '/canvas', label: '画布', icon: 'canvas' },
  { to: '/tools', label: '工具', icon: 'tools' },
  { to: '/audit', label: '审计', icon: 'shield' },
  { to: '/settings', label: '设置', icon: 'settings' }
]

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

onMounted(() => {
  let saved = ''
  try {
    saved = localStorage.getItem('agent-theme') || ''
  } catch (e) {
    /* ignore */
  }
  const prefersDark = window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches
  applyTheme(saved || (prefersDark ? 'dark' : 'light'))
})
</script>
