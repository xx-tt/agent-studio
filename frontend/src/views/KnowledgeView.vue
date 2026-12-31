<template>
  <div class="page">
    <header class="page-head">
      <h2>知识库</h2>
      <p class="page-sub">
        把 PDF / Word / PPT / Excel / Markdown / 文本 放进知识库，对话时先在本地检索再回答，并在回答里标出引用来源。
        索引完全在本机完成，不上传任何服务器。
      </p>
    </header>

    <div v-if="notice.text" class="notice" :class="notice.type">{{ notice.text }}</div>

    <!-- 上传与导入 -->
    <div class="card" data-anchor="kb-upload">
      <h3>添加文档</h3>
      <div class="kb-add-grid">
        <label
          class="kb-drop"
          :class="{ busy: uploading, over: kbDrag }"
          @dragover.prevent="kbDrag = true"
          @dragleave.prevent="kbDrag = false"
          @drop.prevent="onDropKb"
        >
          <input type="file" hidden :disabled="uploading" @change="onUpload" />
          <AppIcon :name="kbDrag ? 'arrowDown' : 'plus'" />
          <span class="kb-drop-title">{{ uploading ? '解析与切分中…' : (kbDrag ? '松开即可加入知识库' : '选择或拖入本地文件上传') }}</span>
          <span class="kb-drop-sub">支持 pdf / docx / pptx / xlsx / md / txt / html / json / csv，单文件 ≤ 30MB</span>
        </label>
        <div class="kb-from-ws">
          <div class="kb-from-title">从工作区导入</div>
          <div class="kb-from-row">
            <input v-model="wsPath" placeholder="例如 reports/季度复盘.docx" @keydown.enter="addFromWorkspace" />
            <button class="btn primary" :disabled="wsBusy || !wsPath.trim()" @click="addFromWorkspace">
              {{ wsBusy ? '导入中…' : '导入' }}
            </button>
          </div>
          <div class="config-meta">直接索引工作区里已有的文件，不用重复上传。</div>
        </div>
      </div>
    </div>

    <!-- 检索测试 -->
    <div class="card" data-anchor="kb-search">
      <h3>检索测试</h3>
      <div class="kb-from-row">
        <input v-model="query" placeholder="输入问题或关键词，看看能检索到哪些片段" @keydown.enter="search" />
        <button class="btn primary" :disabled="searching || !query.trim()" @click="search">
          {{ searching ? '检索中…' : '检索' }}
        </button>
      </div>
      <div v-if="searched && hits.length === 0" class="empty-tip">没有命中任何片段。知识库为空或换个关键词再试。</div>
      <div v-for="h in hits" :key="h.n" class="res-hit kb-hit">
        <div class="res-hit-head">
          <span class="res-cite">[{{ h.n }}] {{ h.doc }}</span>
          <span class="tag">第 {{ h.chunk }} 段</span>
          <span class="tag">得分 {{ fmtScore(h.score) }}</span>
          <span class="res-hit-copy"><CopyButton :text="h.text" variant="mini" title="复制该片段" /></span>
        </div>
        <div class="res-hit-text">{{ h.text }}</div>
      </div>
    </div>

    <!-- 文档列表 -->
    <div class="card" data-anchor="kb-docs">
      <div class="browser-head">
        <h3>已索引文档（{{ docs.length }}）</h3>
        <button class="btn sm" @click="loadDocs">刷新</button>
      </div>
      <div v-if="loading" class="empty-tip">加载中…</div>
      <div v-else-if="docs.length === 0" class="empty-tip">知识库还是空的。上传或从工作区导入一份文档试试。</div>
      <div v-for="d in docs" :key="d.id" class="config-row">
        <div class="config-main">
          <div class="config-name">
            <span class="doc-ico"><AppIcon name="file" /></span>{{ d.name }}
          </div>
          <div class="config-meta">
            {{ d.chunk_count }} 个片段 · {{ fmtSize(d.size) }} · {{ fmtTime(d.created_at) }}<br />
            来源：<span class="mono">{{ d.source }}</span>
          </div>
        </div>
        <div class="config-actions">
          <button class="btn sm danger" :disabled="deleting === d.id" @click="remove(d)">
            {{ deleting === d.id ? '删除中…' : '删除' }}
          </button>
        </div>
      </div>
      <div class="config-meta kb-note">
        检索是混合模式：BM25 关键词打分（中文按双字切分）+ 向量语义检索，两路结果用 RRF 融合排序；
        未配置向量模型或调用失败时自动退化为纯关键词检索，知识库始终可用。对话时命中的片段会拼进系统提示并强制标注来源。
      </div>
      <div class="kb-embed-row">
        <span class="config-meta">
          向量索引：{{ embConfigured ? `已配置（${emb.model || '向量模型'}）` : '未配置向量模型（设置 → 添加模型 → 类型选「向量模型」）' }}
          · 覆盖 {{ emb.covered }}/{{ emb.total }} 个片段
        </span>
        <button class="btn sm" :disabled="rebuilding || emb.total === 0" @click="rebuildEmb">
          {{ rebuilding ? '重建中…' : '重建向量索引' }}
        </button>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref, reactive, computed, onMounted, watch } from 'vue'
import { api, uploadFile } from '../api/client'
import AppIcon from '../components/AppIcon.vue'
import CopyButton from '../components/CopyButton.vue'
import { confirmDialog } from '../utils/confirm'
import { uiRefresh } from '../utils/setupBus'

const docs = ref([])
const loading = ref(true)
const uploading = ref(false)
const kbDrag = ref(false)
const wsPath = ref('')
const wsBusy = ref(false)
const query = ref('')
const searching = ref(false)
const searched = ref(false)
const hits = ref([])
const deleting = ref(null)
const notice = reactive({ text: '', type: 'info' })
const emb = reactive({ configured: false, model: '', covered: 0, total: 0 })
const rebuilding = ref(false)
const embConfigured = computed(() => emb.configured)

async function loadEmbStatus() {
  try {
    const res = await api.get('/kb/embeddings/status')
    emb.configured = !!res.configured
    emb.model = res.model || ''
    emb.covered = res.covered || 0
    emb.total = res.total || 0
  } catch (e) {
    /* 状态读取失败不阻塞页面 */
  }
}

async function rebuildEmb() {
  rebuilding.value = true
  try {
    const res = await api.post('/kb/embeddings/rebuild')
    say(`已为 ${res.embedded}/${res.total} 个片段生成向量索引${res.model ? `（${res.model}）` : ''}`, 'success')
  } catch (e) {
    say(e.message || String(e), 'error')
  } finally {
    rebuilding.value = false
    loadEmbStatus()
  }
}

function say(text, type = 'info') {
  notice.text = text
  notice.type = type
  if (text) setTimeout(() => { if (notice.text === text) notice.text = '' }, 5000)
}

function fmtSize(n) {
  if (n === null || n === undefined) return '—'
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`
  return `${(n / 1024 / 1024).toFixed(1)} MB`
}

function fmtTime(iso) {
  if (!iso) return '—'
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString('zh-CN', { hour12: false })
}

function fmtScore(s) {
  return typeof s === 'number' ? s.toFixed(2) : s
}

async function loadDocs() {
  loading.value = true
  try {
    docs.value = await api.get('/kb/documents')
  } catch (e) {
    say(e.message || String(e), 'error')
  } finally {
    loading.value = false
  }
}

async function uploadOne(file) {
  if (!file) return
  uploading.value = true
  try {
    const res = await uploadFile('/kb/documents/upload', file)
    say(`已索引 ${res.name}（${res.chunk_count} 个片段）`, 'success')
    await loadDocs()
    loadEmbStatus()
  } catch (e) {
    say(e.message || String(e), 'error')
  } finally {
    uploading.value = false
  }
}

async function onUpload(ev) {
  const file = ev.target.files && ev.target.files[0]
  ev.target.value = ''
  if (!file) return
  await uploadOne(file)
}

async function onDropKb(ev) {
  kbDrag.value = false
  if (uploading.value) return
  const file = ev.dataTransfer && ev.dataTransfer.files && ev.dataTransfer.files[0]
  if (file) await uploadOne(file)
  else say('没有读到拖入的文件，请点击选择本地文件', 'error')
}

async function addFromWorkspace() {
  const path = wsPath.value.trim()
  if (!path) return
  wsBusy.value = true
  try {
    const res = await api.post('/kb/documents/from-workspace', { path })
    say(`已索引 ${res.name}（${res.chunk_count} 个片段）`, 'success')
    wsPath.value = ''
    await loadDocs()
    loadEmbStatus()
  } catch (e) {
    say(e.message || String(e), 'error')
  } finally {
    wsBusy.value = false
  }
}

async function search() {
  const q = query.value.trim()
  if (!q) return
  searching.value = true
  searched.value = true
  try {
    const res = await api.post('/kb/search', { query: q, top_k: 5 })
    hits.value = res.results || []
    const retrieval = res.retrieval || {}
    const modeText = retrieval.mode === 'hybrid' ? '混合检索（关键词 + 向量）' : '关键词检索'
    const note = retrieval.note ? `；${retrieval.note}` : ''
    say(`本次使用${modeText}${note}`, retrieval.note ? 'info' : 'success')
  } catch (e) {
    hits.value = []
    say(e.message || String(e), 'error')
  } finally {
    searching.value = false
  }
}

async function remove(d) {
  const ok = await confirmDialog({
    title: '删除知识库文档',
    message: `确定从知识库删除「${d.name}」？\n删除后它的片段不再参与检索，需要重新添加才能恢复。`,
    confirmText: '删除',
    danger: true
  })
  if (!ok) return
  deleting.value = d.id
  try {
    await api.del(`/kb/documents/${d.id}`)
    say('已删除', 'success')
    await loadDocs()
  } catch (e) {
    say(e.message || String(e), 'error')
  } finally {
    deleting.value = null
  }
}

onMounted(() => {
  loadDocs()
  loadEmbStatus()
})

watch(uiRefresh, () => {
  loadDocs()
  loadEmbStatus()
})
</script>
