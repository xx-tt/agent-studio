<template>
  <aside class="files-panel" :style="{ width: width + 'px' }">
    <header class="files-panel-head">
      <div class="files-panel-title">
        <AppIcon :name="view === 'trash' ? 'trash' : 'folder'" :stroke-width="1.8" />
        <span>{{ view === 'trash' ? '回收站' : '文件' }}</span>
      </div>
      <div class="files-panel-actions">
        <template v-if="view === 'trash'">
          <button class="icon-btn" title="返回文件列表" aria-label="返回文件列表" @click="switchView('files')">
            <AppIcon name="close" :stroke-width="1.9" />
          </button>
        </template>
        <template v-else>
          <button class="icon-btn" :class="{ active: toolsOpen }" title="调节：搜索 / 排序 / 批量" aria-label="调节文件列表" @click="toolsOpen = !toolsOpen">
            <AppIcon name="settings" :stroke-width="1.8" />
          </button>
          <button class="icon-btn" title="回收站" aria-label="回收站" @click="switchView('trash')">
            <AppIcon name="trash" :stroke-width="1.8" />
          </button>
          <button class="icon-btn" title="刷新列表" aria-label="刷新列表" :disabled="loading" @click="refresh">
            <AppIcon name="refresh" :stroke-width="1.8" />
          </button>
          <button class="icon-btn" title="收起文件区" aria-label="收起文件区" @click="$emit('close')">
            <AppIcon name="close" :stroke-width="1.9" />
          </button>
        </template>
      </div>
    </header>

    <div v-if="view === 'files' && toolsOpen" class="files-tools">
      <div class="files-tools-row">
        <input v-model="query" class="files-search" placeholder="搜索文件名…" aria-label="搜索文件名" />
        <button class="btn sm" :class="{ active: selectMode }" @click="toggleSelectMode">{{ selectMode ? '完成' : '多选' }}</button>
      </div>
      <div class="files-tools-row">
        <span class="files-tools-label">排序</span>
        <button v-for="s in sorts" :key="s.value" class="chip-btn" :class="{ active: sortBy === s.value }" @click="sortBy = s.value">{{ s.label }}</button>
      </div>
    </div>

    <div v-if="view === 'files' && selectMode" class="files-batch-bar">
      <span>已选 {{ selected.size }} 项</span>
      <div class="files-batch-ops">
        <button class="btn sm danger" :disabled="!selected.size || busy" @click="batchDelete">批量删除</button>
        <button class="btn sm" @click="clearSelection">清空</button>
      </div>
    </div>

    <div v-if="view === 'files' && loading && !uploads.length && !artifacts.length" class="files-empty">正在加载文件…</div>
    <div v-else-if="error" class="files-empty">{{ error }}</div>

    <div v-else-if="view === 'trash'" class="files-scroll">
      <div v-if="!trashItems.length" class="files-group-empty">回收站是空的。删除的文件会暂存在这里，可随时恢复。</div>
      <div v-for="t in trashItems" :key="t.id" class="file-row trash-row" @contextmenu.prevent="openTrashMenu($event, t)">
        <span class="file-row-ico"><AppIcon name="trash" :stroke-width="1.8" /></span>
        <div class="file-row-main">
          <div class="file-row-name">{{ t.name }}</div>
          <div class="file-row-sub">{{ t.path }}<template v-if="t.size"> · {{ formatSize(t.size) }}</template></div>
        </div>
        <div class="file-row-ops">
          <button class="icon-btn" title="恢复" aria-label="恢复" :disabled="busy" @click="restoreItem(t)"><AppIcon name="undo" :stroke-width="1.9" /></button>
          <button class="icon-btn" title="彻底删除" aria-label="彻底删除" :disabled="busy" @click="purgeItem(t)">
            <AppIcon name="close" :stroke-width="1.9" />
          </button>
        </div>
      </div>
    </div>

    <div v-else class="files-scroll">
      <section v-for="group in groups" :key="group.key" class="files-group">
        <div class="files-group-head">
          <span>{{ group.label }}</span>
          <em>{{ group.rows.length }}</em>
        </div>
        <div v-if="!group.rows.length" class="files-group-empty">{{ group.empty }}</div>
        <template v-for="f in group.rows" :key="rowKey(group.key, f)">
          <div
            class="file-row"
            :class="{ editing: editingKey === rowKey(group.key, f), selected: selected.has(rowKey(group.key, f)) }"
            :title="f.path"
            @click="onRowClick(group.key, f)"
            @contextmenu.prevent="openContextMenu($event, group.key, f)"
          >
            <template v-if="editingKey === rowKey(group.key, f)">
              <span class="file-row-ico"><AppIcon :name="fileIcon(f.kind)" :stroke-width="1.8" /></span>
              <input
                :ref="setRenameInput"
                v-model="editName"
                class="file-edit-input"
                maxlength="180"
                aria-label="重命名文件"
                @click.stop
                @keydown.enter.prevent="saveRename(f)"
                @keydown.esc.prevent="closeEdit"
              />
              <button class="btn sm primary" :disabled="busy" @click.stop="saveRename(f)">保存</button>
              <button class="btn sm" @click.stop="closeEdit">取消</button>
            </template>
            <template v-else>
              <input
                v-if="selectMode"
                type="checkbox"
                class="file-check"
                :checked="selected.has(rowKey(group.key, f))"
                @click.stop
                @change="toggleSelect(rowKey(group.key, f))"
              />
              <span class="file-row-ico"><AppIcon :name="fileIcon(f.kind)" :stroke-width="1.8" /></span>
              <div class="file-row-main">
                <div class="file-row-name">{{ f.title || f.name }}</div>
                <div class="file-row-sub">{{ f.path }}<template v-if="f.size"> · {{ formatSize(f.size) }}</template></div>
              </div>
              <div class="file-row-ops" @click.stop>
                <button class="icon-btn" title="用本机程序打开" @click="openLocal(f)"><AppIcon name="appWindow" :stroke-width="1.8" /></button>
                <button class="icon-btn" title="打开所在文件夹" @click="reveal(f)"><AppIcon name="folder" :stroke-width="1.8" /></button>
                <button class="icon-btn" title="下载" @click="download(f)"><AppIcon name="arrowDown" :stroke-width="1.8" /></button>
              </div>
            </template>
          </div>
        </template>
      </section>
    </div>

    <div v-if="undoItem" class="files-undo-bar">
      <span>已移入回收站：{{ undoItem.name }}</span>
      <button class="btn sm" @click="undoDelete">撤销</button>
    </div>
    <div v-else-if="notice" class="files-notice">{{ notice }}</div>
    <div v-if="actionError" class="files-action-error">{{ actionError }}</div>
    <footer class="files-panel-foot">
      {{ view === 'trash' ? '右键文件可恢复或彻底删除' : '点文件真实预览 · 右键文件可重命名 / 删除 / 更多操作' }}
    </footer>

    <teleport to="body">
      <div
        v-if="menu.open"
        class="files-context-menu"
        :style="{ left: menu.x + 'px', top: menu.y + 'px' }"
        @click.stop
        @contextmenu.prevent
      >
        <template v-if="menu.kind === 'file'">
          <div class="fcm-title" :title="absPathOf(menu.f)">{{ menu.f.name }}</div>
          <button class="fcm-item" @click="menuAction('preview')"><AppIcon name="eye" :stroke-width="1.8" />真实预览</button>
          <button class="fcm-item" @click="menuAction('rename')"><AppIcon name="edit" :stroke-width="1.8" />重命名</button>
          <button class="fcm-item danger" @click="menuAction('delete')"><AppIcon name="trash" :stroke-width="1.8" />删除（可撤销）</button>
          <button class="fcm-item" @click="menuAction('duplicate')"><AppIcon name="copy" :stroke-width="1.8" />复制副本</button>
          <button class="fcm-item" @click="menuAction('attach')"><AppIcon name="plus" :stroke-width="1.8" />附到输入框</button>
          <button class="fcm-item" @click="menuAction('kb')"><AppIcon name="knowledge" :stroke-width="1.8" />加入知识库</button>
          <button class="fcm-item" @click="menuAction('path')"><AppIcon name="file" :stroke-width="1.8" />复制路径</button>
          <div class="fcm-sep"></div>
          <button class="fcm-item" @click="menuAction('open')"><AppIcon name="appWindow" :stroke-width="1.8" />用本机程序打开</button>
          <button class="fcm-item" @click="menuAction('reveal')"><AppIcon name="folder" :stroke-width="1.8" />打开所在文件夹</button>
          <button class="fcm-item" @click="menuAction('download')"><AppIcon name="arrowDown" :stroke-width="1.8" />下载</button>
        </template>
        <template v-else-if="menu.kind === 'trash'">
          <div class="fcm-title" :title="menu.f.path">{{ menu.f.name }}</div>
          <button class="fcm-item" @click="menuAction('restore')"><AppIcon name="undo" :stroke-width="1.8" />恢复</button>
          <button class="fcm-item danger" @click="menuAction('purge')"><AppIcon name="close" :stroke-width="1.8" />彻底删除</button>
        </template>
      </div>
    </teleport>
  </aside>
</template>

<script setup>
import { ref, computed, watch, onMounted, onBeforeUnmount, nextTick } from 'vue'
import AppIcon from './AppIcon.vue'
import { api, fetchBlob } from '../api/client'
import { artifactIcon } from '../utils/icons'
import { uiRefresh, emitRefresh, emitAttachFile } from '../utils/setupBus'
import { confirmDialog } from '../utils/confirm'

const props = defineProps({
  width: { type: Number, default: 270 }
})
const emit = defineEmits(['close', 'preview', 'changed'])

const uploads = ref([])
const artifacts = ref([])
const trashItems = ref([])
const loading = ref(false)
const error = ref('')
const actionError = ref('')
const notice = ref('')

const view = ref('files')
const toolsOpen = ref(false)
const query = ref('')
const sortBy = ref('recent')
const sorts = [
  { value: 'recent', label: '最近' },
  { value: 'name', label: '名称' },
  { value: 'size', label: '大小' }
]
const selectMode = ref(false)
const selected = ref(new Set())
const editingKey = ref('')
const editName = ref('')
const renameInput = ref(null)
const menu = ref({ open: false, x: 0, y: 0, kind: '', group: '', f: null })
const busy = ref(false)
const undoItem = ref(null)
let undoTimer = null
let noticeTimer = null

const canOpenLocal = () => !!(window.agentRuntime && window.agentRuntime.openFile)
const canReveal = () => !!(window.agentRuntime && window.agentRuntime.showItem)

function fileIcon(kind) {
  return artifactIcon(kind || 'file') || 'file'
}
function formatSize(n) {
  if (n == null || !Number.isFinite(Number(n))) return ''
  const v = Number(n)
  if (v < 1024) return `${v} B`
  if (v < 1024 * 1024) return `${(v / 1024).toFixed(1)} KB`
  return `${(v / 1024 / 1024).toFixed(1)} MB`
}
function absPathOf(f) {
  return f.abs_path || ''
}
function fileUrlOf(f) {
  return f.file_url || (f.id ? `/api/artifacts/${f.id}/file` : '')
}
function rowKey(group, f) {
  return `${group}:${f.id || f.abs_path || f.path}`
}
function showNotice(msg) {
  actionError.value = ''
  notice.value = msg
  clearTimeout(noticeTimer)
  noticeTimer = setTimeout(() => { notice.value = '' }, 2600)
}
function fail(e, prefix) {
  notice.value = ''
  actionError.value = `${prefix}：${e.message || e}`
}

function sortRows(list) {
  const q = query.value.trim().toLowerCase()
  let out = q
    ? list.filter((f) => ((f.title || f.name || '').toLowerCase().includes(q) || (f.path || '').toLowerCase().includes(q)))
    : [...list]
  if (sortBy.value === 'name') {
    out.sort((a, b) => (a.title || a.name || '').localeCompare(b.title || b.name || '', 'zh-CN'))
  } else if (sortBy.value === 'size') {
    out.sort((a, b) => Number(b.size || 0) - Number(a.size || 0))
  } else {
    out.sort((a, b) => String(b.mtime || b.created_at || '').localeCompare(String(a.mtime || a.created_at || '')))
  }
  return out
}
const groups = computed(() => [
  { key: 'upload', label: '我上传的文件', rows: sortRows(uploads.value), empty: '拖入对话的文件会显示在这里' },
  { key: 'artifact', label: '生成的文件 / 产物', rows: sortRows(artifacts.value), empty: '生成的 Word / PDF / 表格等会显示在这里' }
])
const allRows = computed(() => [
  ...groups.value[0].rows.map((f) => ({ group: 'upload', f })),
  ...groups.value[1].rows.map((f) => ({ group: 'artifact', f }))
])

function previewArtifact(f) {
  if (!f.id) return
  emit('preview', { id: f.id, kind: f.kind, title: f.title || f.name, path: f.path, size: f.size, abs_path: f.abs_path })
}
function previewUpload(f) {
  const abs = absPathOf(f)
  if (!abs) return
  emit('preview', {
    file_path: abs,
    path: f.path,
    name: f.name,
    size: f.size,
    kind: (f.name || '').split('.').pop()?.toLowerCase()
  })
}
function previewRow(group, f) {
  if (group === 'artifact') previewArtifact(f)
  else previewUpload(f)
}
function onRowClick(group, f) {
  if (selectMode.value) {
    toggleSelect(rowKey(group, f))
    return
  }
  previewRow(group, f)
}

async function openLocal(f) {
  actionError.value = ''
  const abs = absPathOf(f)
  if (!canOpenLocal() || !abs) {
    actionError.value = '仅桌面客户端支持用本机程序打开'
    return
  }
  const ok = await window.agentRuntime.openFile(abs)
  if (!ok) actionError.value = '打开失败，请确认文件仍存在'
}
async function reveal(f) {
  actionError.value = ''
  const abs = absPathOf(f)
  if (!canReveal() || !abs) {
    actionError.value = '仅桌面客户端支持定位文件'
    return
  }
  const ok = await window.agentRuntime.showItem(abs)
  if (!ok) actionError.value = '定位失败，请确认文件仍存在'
}
async function download(f) {
  actionError.value = ''
  const url = fileUrlOf(f)
  if (!url) return
  try {
    const blob = await fetchBlob(url)
    const href = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = href
    a.download = f.name || f.title || 'file'
    document.body.appendChild(a)
    a.click()
    a.remove()
    setTimeout(() => URL.revokeObjectURL(href), 5000)
  } catch (e) {
    fail(e, '下载失败')
  }
}

// ---------- 右键菜单与行内重命名 ----------
function closeMenu() {
  if (menu.value.open) menu.value = { ...menu.value, open: false }
}
function positionMenu(e, kind) {
  const w = 200
  const h = kind === 'file' ? 360 : 110
  return {
    x: Math.max(8, Math.min(e.clientX, window.innerWidth - w - 8)),
    y: Math.max(8, Math.min(e.clientY, window.innerHeight - h - 8))
  }
}
function openContextMenu(e, group, f) {
  const { x, y } = positionMenu(e, 'file')
  menu.value = { open: true, x, y, kind: 'file', group, f }
}
function openTrashMenu(e, t) {
  const { x, y } = positionMenu(e, 'trash')
  menu.value = { open: true, x, y, kind: 'trash', group: 'trash', f: t }
}
function onGlobalKey(e) {
  if (e.key === 'Escape') closeMenu()
}
function menuAction(action) {
  const { group, f } = menu.value
  if (!f) return
  closeMenu()
  if (action === 'preview') previewRow(group, f)
  else if (action === 'rename') {
    const key = rowKey(group, f)
    editingKey.value = key
    editName.value = f.name || ''
    nextTick(() => {
      const el = renameInput.value
      if (!el) return
      el.focus()
      const dot = editName.value.lastIndexOf('.')
      el.setSelectionRange(0, dot > 0 ? dot : editName.value.length)
    })
  } else if (action === 'delete') deleteRow(group, f)
  else if (action === 'duplicate') duplicateRow(f)
  else if (action === 'attach') attachRow(f)
  else if (action === 'kb') addToKb(f)
  else if (action === 'path') copyPath(f)
  else if (action === 'open') openLocal(f)
  else if (action === 'reveal') reveal(f)
  else if (action === 'download') download(f)
  else if (action === 'restore') restoreItem(f)
  else if (action === 'purge') purgeItem(f)
}
function setRenameInput(el) {
  if (el) renameInput.value = el
}
function closeEdit() {
  editingKey.value = ''
}
async function saveRename(f) {
  if (busy.value) return
  const name = editName.value.trim()
  if (!name) {
    actionError.value = '文件名不能为空'
    return
  }
  busy.value = true
  try {
    await api.post('/files/rename', { path: absPathOf(f), name, artifact_id: f.id || '' })
    closeEdit()
    showNotice('已重命名')
    await refresh()
    emit('changed')
  } catch (e) {
    fail(e, '重命名失败')
  } finally {
    busy.value = false
  }
}
async function deleteRow(group, f) {
  if (busy.value) return
  const key = rowKey(group, f)
  busy.value = true
  try {
    const res = await api.post('/files/trash', { path: absPathOf(f), artifact_id: f.id || '' })
    closeEdit()
    undoItem.value = { id: res.id, name: res.name }
    clearTimeout(undoTimer)
    undoTimer = setTimeout(() => { undoItem.value = null }, 7000)
    selected.value.delete(key)
    selected.value = new Set(selected.value)
    await refresh()
    emit('changed')
  } catch (e) {
    fail(e, '删除失败')
  } finally {
    busy.value = false
  }
}
async function duplicateRow(f) {
  if (busy.value) return
  busy.value = true
  try {
    const res = await api.post('/files/duplicate', { path: absPathOf(f), artifact_id: f.id || '' })
    showNotice(`已生成副本：${res.name}`)
    await refresh()
    emit('changed')
  } catch (e) {
    fail(e, '复制失败')
  } finally {
    busy.value = false
  }
}
function attachRow(f) {
  emitAttachFile({ path: f.path, name: f.name, size: f.size || 0 })
  showNotice(`已附到输入框：${f.name}`)
}
async function addToKb(f) {
  if (busy.value) return
  busy.value = true
  try {
    await api.post('/kb/documents/from-workspace', { path: f.path })
    showNotice(`已加入知识库：${f.name}`)
    emit('changed')
  } catch (e) {
    fail(e, '加入知识库失败')
  } finally {
    busy.value = false
  }
}
async function copyPath(f) {
  const text = absPathOf(f)
  try {
    await navigator.clipboard.writeText(text)
    showNotice('已复制完整路径')
  } catch (e) {
    actionError.value = `复制失败：${text}`
  }
}

// ---------- 多选 / 批量 ----------
function toggleSelectMode() {
  selectMode.value = !selectMode.value
  selected.value = new Set()
  closeEdit()
}
function toggleSelect(key) {
  const s = new Set(selected.value)
  if (s.has(key)) s.delete(key)
  else s.add(key)
  selected.value = s
}
function clearSelection() {
  selected.value = new Set()
}
async function batchDelete() {
  if (busy.value || !selected.value.size) return
  const keys = new Set(selected.value)
  const rows = allRows.value.filter(({ group, f }) => keys.has(rowKey(group, f)))
  busy.value = true
  let ok = 0
  let lastErr = ''
  for (const { f } of rows) {
    try {
      await api.post('/files/trash', { path: absPathOf(f), artifact_id: f.id || '' })
      ok += 1
    } catch (e) {
      lastErr = e.message || String(e)
    }
  }
  busy.value = false
  clearSelection()
  closeEdit()
  if (ok) showNotice(`已将 ${ok} 个文件移入回收站，可在回收站恢复`)
  if (lastErr) actionError.value = `部分文件删除失败：${lastErr}`
  await refresh()
  emit('changed')
}

// ---------- 回收站 ----------
async function loadTrash() {
  try {
    const data = await api.get('/files/trash')
    trashItems.value = data.items || []
  } catch (e) {
    fail(e, '加载回收站失败')
  }
}
async function switchView(v) {
  view.value = v
  closeEdit()
  actionError.value = ''
  notice.value = ''
  if (v === 'trash') await loadTrash()
  else await refresh()
}
async function restoreItem(t) {
  if (busy.value) return
  busy.value = true
  try {
    await api.post(`/files/trash/${encodeURIComponent(t.id)}/restore`)
    showNotice(`已恢复：${t.name}`)
    await loadTrash()
    emit('changed')
  } catch (e) {
    fail(e, '恢复失败')
  } finally {
    busy.value = false
  }
}
async function purgeItem(t) {
  if (busy.value) return
  const ok = await confirmDialog({
    title: '彻底删除文件',
    message: `「${t.name}」将从回收站永久移除，无法恢复。确定继续吗？`,
    confirmText: '彻底删除',
    danger: true
  })
  if (!ok) return
  busy.value = true
  try {
    await api.del(`/files/trash/${encodeURIComponent(t.id)}`)
    showNotice('已彻底删除')
    await loadTrash()
  } catch (e) {
    fail(e, '彻底删除失败')
  } finally {
    busy.value = false
  }
}
async function undoDelete() {
  const item = undoItem.value
  if (!item) return
  undoItem.value = null
  clearTimeout(undoTimer)
  try {
    await api.post(`/files/trash/${encodeURIComponent(item.id)}/restore`)
    showNotice(`已恢复：${item.name}`)
    await refresh()
    emit('changed')
  } catch (e) {
    fail(e, '撤销失败，可在回收站重试')
  }
}

async function refresh() {
  loading.value = true
  error.value = ''
  try {
    const data = await api.get('/files/panel')
    uploads.value = data.uploads || []
    artifacts.value = data.artifacts || []
  } catch (e) {
    error.value = `加载失败：${e.message || e}`
  } finally {
    loading.value = false
  }
}

defineExpose({ refresh })
onMounted(() => {
  refresh()
  window.addEventListener('click', closeMenu)
  window.addEventListener('keydown', onGlobalKey)
  window.addEventListener('resize', closeMenu)
  window.addEventListener('scroll', closeMenu, true)
})
watch(uiRefresh, (v) => {
  if (v && v.what === 'files' && view.value === 'files') refresh()
})
onBeforeUnmount(() => {
  clearTimeout(undoTimer)
  clearTimeout(noticeTimer)
  window.removeEventListener('click', closeMenu)
  window.removeEventListener('keydown', onGlobalKey)
  window.removeEventListener('resize', closeMenu)
  window.removeEventListener('scroll', closeMenu, true)
})
</script>
