<template>
  <teleport to="body">
    <transition name="drawer">
      <div v-if="artifact" class="drawer-mask" @click.self="$emit('close')">
        <aside class="preview-drawer">
          <header class="preview-head">
            <div class="preview-title">
              <span class="preview-kind">{{ kindLabel }}</span>
              <span class="preview-name">{{ artifact.title || artifact.name || '文件预览' }}</span>
              <span v-if="realPreview" class="preview-real-tag" title="按磁盘真实文件渲染，保留原排版">真实预览</span>
            </div>
            <div class="preview-actions">
              <button class="icon-btn always" title="刷新预览" aria-label="刷新预览" @click="reload">
                <AppIcon name="refresh" :stroke-width="1.9" />
              </button>
              <button v-if="canOpenLocal" class="btn sm primary" :disabled="opening || !exists" title="用本机默认程序打开" @click="openLocal">
                {{ opening ? '打开中…' : '用本机程序打开' }}
              </button>
              <button class="btn sm" :disabled="downloading || !exists" :title="exists ? '下载原文件到本机下载目录' : '文件已不存在'" @click="download">
                {{ downloading ? '下载中…' : '下载原文件' }}
              </button>
              <button v-if="isArtifact" class="btn sm danger" :disabled="deleting" @click="remove">
                {{ deleting ? '删除中…' : '删除' }}
              </button>
              <button class="icon-btn always" title="关闭" @click="$emit('close')">
                <AppIcon name="close" :stroke-width="2" />
              </button>
            </div>
          </header>
          <div class="preview-meta">
            <span class="preview-path">{{ displayPath }}</span>
            <span v-if="artifact.size" class="preview-size">{{ formatSize(artifact.size) }}</span>
            <CopyButton v-if="displayPath" :text="absPath || displayPath" label="复制路径" variant="ghost" />
            <button v-if="absPath && canReveal" class="link-btn" @click="reveal">在文件夹中显示</button>
          </div>
          <div class="preview-body">
            <div v-if="loading" class="preview-loading">
              <span class="spinner"></span> 正在加载预览…
            </div>
            <div v-else-if="error" class="notice error">{{ error }}</div>
            <iframe
              v-else-if="mode === 'html'"
              class="preview-frame"
              :srcdoc="html"
              sandbox="allow-popups"
              title="文件真实预览"
            ></iframe>
            <iframe v-else-if="mode === 'pdf'" class="preview-frame" :src="blobUrl" title="PDF 预览"></iframe>
            <div v-else-if="mode === 'image'" class="preview-image-wrap">
              <img :src="blobUrl" :alt="artifact.title || '图片预览'" />
            </div>
            <div v-else class="empty-tip">{{ error || '该类型暂不支持内嵌预览，可用本机程序打开。' }}</div>
          </div>
        </aside>
      </div>
    </transition>
  </teleport>
</template>

<script setup>
import { ref, computed, watch, onBeforeUnmount } from 'vue'
import { api, fetchBlob } from '../api/client'
import AppIcon from './AppIcon.vue'
import CopyButton from './CopyButton.vue'
import { confirmDialog } from '../utils/confirm'

const props = defineProps({
  artifact: { type: Object, default: null }
})
const emit = defineEmits(['close', 'deleted'])

const loading = ref(false)
const error = ref('')
const mode = ref('')
const html = ref('')
const blobUrl = ref('')
const fileUrl = ref('')
const realPreview = ref(false)
const absPath = ref('')
const displayPath = ref('')
const fileName = ref('')
const exists = ref(false)
const downloading = ref(false)
const opening = ref(false)
const canOpenLocal = computed(() => !!(window.agentRuntime && window.agentRuntime.openFile))
const deleting = ref(false)

const isArtifact = computed(() => !!(props.artifact && props.artifact.id))
const kindLabel = computed(() => {
  const a = props.artifact || {}
  const k = a.kind || (a.name || a.title || '').split('.').pop()?.toLowerCase()
  const map = { pptx: 'PPTX 演示文稿', docx: 'Word 文档', xlsx: 'Excel 表格', pdf: 'PDF 文档', image: '图片',
    txt: '文本', md: 'Markdown', csv: 'CSV 表格', json: 'JSON' }
  return map[k] || (isArtifact.value ? '交付物' : '文件')
})
const canReveal = computed(() => !!(window.agentRuntime && window.agentRuntime.showItem))

function formatSize(n) {
  if (n == null) return ''
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`
  return `${(n / 1024 / 1024).toFixed(1)} MB`
}

function revoke() {
  if (blobUrl.value) {
    URL.revokeObjectURL(blobUrl.value)
    blobUrl.value = ''
  }
}

async function load() {
  const art = props.artifact
  if (!art) return
  revoke()
  loading.value = true
  error.value = ''
  mode.value = ''
  html.value = ''
  absPath.value = ''
  displayPath.value = ''
  fileUrl.value = ''
  realPreview.value = false
  exists.value = false
  fileName.value = ''
  try {
    const info = isArtifact.value
      ? await api.get(`/artifacts/${art.id}/preview`)
      : await api.get(`/files/preview?path=${encodeURIComponent(art.file_path || art.path || '')}`)
    absPath.value = info.abs_path || art.abs_path || ''
    displayPath.value = info.path || art.path || ''
    fileName.value = info.name || art.name || art.title || '文件'
    exists.value = !!info.exists
    realPreview.value = !!info.real_preview
    if (!info.exists) {
      error.value = '文件已被移动或删除，无法预览。'
      return
    }
    mode.value = info.mode
    fileUrl.value = info.file_url || (isArtifact.value ? `/artifacts/${art.id}/file` : '')
    if (info.mode === 'html') {
      html.value = info.html || ''
    } else if (info.mode === 'none') {
      error.value = info.message || '该类型暂不支持内嵌预览，可用本机程序打开。'
    } else if (fileUrl.value) {
      const blob = await fetchBlob(fileUrl.value)
      blobUrl.value = URL.createObjectURL(blob)
    }
  } catch (e) {
    error.value = e.message || String(e)
  } finally {
    loading.value = false
  }
}

function reload() {
  load()
}

function reveal() {
  if (window.agentRuntime && window.agentRuntime.showItem && absPath.value) {
    window.agentRuntime.showItem(absPath.value)
  }
}

async function openLocal() {
  if (opening.value || !absPath.value || !window.agentRuntime?.openFile) return
  opening.value = true
  try {
    const ok = await window.agentRuntime.openFile(absPath.value)
    if (!ok) error.value = '本机打开失败，请确认文件仍存在'
  } catch (e) {
    error.value = `打开失败：${e.message || e}`
  } finally {
    opening.value = false
  }
}

async function download() {
  if (!props.artifact || !fileUrl.value || downloading.value) return
  downloading.value = true
  try {
    const blob = await fetchBlob(fileUrl.value)
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = fileName.value || 'file'
    document.body.appendChild(a)
    a.click()
    a.remove()
    setTimeout(() => URL.revokeObjectURL(url), 5000)
  } catch (e) {
    error.value = `下载失败：${e.message || e}`
  } finally {
    downloading.value = false
  }
}

async function remove() {
  const art = props.artifact
  if (!art || !isArtifact.value || deleting.value) return
  const ok = await confirmDialog({
    title: '删除产物',
    message: `确定删除「${art.title || fileName.value || '这个产物'}」？\n磁盘上的原文件也会一并删除，无法恢复（工作区里仍保留的历史备份不受影响）。`,
    confirmText: '删除',
    danger: true
  })
  if (!ok) return
  deleting.value = true
  try {
    await api.del(`/artifacts/${art.id}`)
    emit('deleted', art.id)
    emit('close')
  } catch (e) {
    error.value = `删除失败：${e.message || e}`
  } finally {
    deleting.value = false
  }
}

watch(
  () => props.artifact,
  (a) => {
    if (a && (a.id || a.path)) load()
    else revoke()
  },
  { immediate: true }
)

onBeforeUnmount(revoke)
</script>
