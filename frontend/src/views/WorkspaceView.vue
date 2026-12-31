<template>
  <div class="page">
    <header class="page-head">
      <h2>工作区</h2>
      <p class="page-sub">
        Agent 只能读写这里列出的目录；写操作的每次改动都会留快照，随时可撤销。
      </p>
    </header>

    <div v-if="notice.text" class="notice" :class="notice.type">{{ notice.text }}</div>

    <!-- 目录白名单 -->
    <div class="card">
      <h3>授权目录</h3>
      <div class="form-grid">
        <label class="span-2">
          工作区根目录
          <input v-model="cfg.root" placeholder="默认 data/workspace" />
          <span class="form-hint">相对路径以应用数据目录为基准，也可以填绝对路径</span>
        </label>
        <label class="span-2">
          额外授权目录（每行一个）
          <textarea v-model="extraText" rows="3" placeholder="D:/projects/demo"></textarea>
          <span class="form-hint">文件工具、命令执行和产物输出都只能落在这些目录里</span>
        </label>
      </div>
      <div class="form-foot">
        <button class="btn primary" :disabled="savingCfg" @click="saveConfig">
          {{ savingCfg ? '保存中…' : '保存目录配置' }}
        </button>
      </div>
    </div>

    <!-- 文件浏览 -->
    <div class="card">
      <div class="browser-head">
        <h3>文件</h3>
        <div class="browser-tools">
          <button class="btn sm" :disabled="curPath === '.'" @click="goUp">上一级</button>
          <button class="btn sm" @click="loadDir(curPath)">刷新</button>
          <label class="check sm"><input v-model="showHidden" type="checkbox" @change="loadDir(curPath)" /> 显示隐藏</label>
        </div>
      </div>
      <div class="path-bar">
        <span class="path-seg" v-for="(seg, i) in crumbs" :key="i" @click="loadDir(seg.path)">{{ seg.name }}</span>
        <span v-if="truncated" class="tag warn">条目过多，已截断</span>
      </div>

      <div v-if="loadingDir" class="empty-tip">加载中…</div>
      <div v-else-if="entries.length === 0" class="empty-tip">这个目录是空的。可以让 Agent 在这里生成文件，或把文件拖进来。</div>
      <table v-else class="file-table">
        <thead>
          <tr>
            <th>名称</th>
            <th class="col-size">大小</th>
            <th class="col-time">修改时间</th>
            <th class="col-ops">操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="e in entries" :key="e.path">
            <td :style="{ paddingLeft: 10 + (e.depth - 1) * 16 + 'px' }">
              <button v-if="e.type === 'dir'" class="file-link" @click="loadDir(e.path)">
                <AppIcon name="folder" /> {{ e.name }}
              </button>
              <button v-else class="file-link" @click="openFile(e)">
                <AppIcon name="file" /> {{ e.name }}
              </button>
            </td>
            <td class="col-size">{{ e.type === 'dir' ? '—' : fmtSize(e.size) }}</td>
            <td class="col-time">{{ fmtTime(e.mtime) }}</td>
            <td class="col-ops">
              <template v-if="e.type === 'file'">
                <button class="link-btn" @click="openFile(e)">预览</button>
                <button class="link-btn" :disabled="kbBusy === e.path" @click="addToKb(e)">
                  {{ kbBusy === e.path ? '索引中…' : '加入知识库' }}
                </button>
                <button class="link-btn" @click="download(e)">下载</button>
              </template>
              <button v-else class="link-btn" @click="loadDir(e.path)">打开</button>
            </td>
          </tr>
        </tbody>
      </table>
      <div
        class="upload-drop"
        :class="{ over: wsDrag }"
        @dragover.prevent="wsDrag = true"
        @dragleave.prevent="wsDrag = false"
        @drop.prevent="onDropWs"
      >
        <label class="btn sm">
          <AppIcon name="plus" :stroke-width="2" />上传文件到工作区
          <input type="file" hidden @change="uploadToWorkspace" />
        </label>
        <span class="config-meta">{{ wsDrag ? '松开即可上传到当前目录' : '也可以把文件直接拖到这里；单文件 ≤ 20MB，上传的文件会写入当前目录，并直接记入审计' }}</span>
      </div>
    </div>

    <!-- 最近改动 -->
    <div class="card">
      <div class="browser-head">
        <h3>可撤销的改动</h3>
        <button class="btn sm" @click="loadChanges">刷新</button>
      </div>
      <div v-if="changes.length === 0" class="empty-tip">还没有未撤销的写入改动。</div>
      <div v-for="c in changes" :key="c.id" class="config-row">
        <div class="config-main">
          <div class="config-name">
            <span class="tag">{{ c.kind }}</span>
            <span class="mono">{{ c.path }}</span>
          </div>
          <div class="config-meta">
            {{ c.tool }} · {{ fmtTime(c.created_at) }}
            <span v-if="!c.backup" class="tag warn">无备份</span>
            <span v-if="c.rolled_back" class="tag">已撤销</span>
          </div>
        </div>
        <div class="config-actions">
          <button v-if="!c.rolled_back" class="btn sm danger" :disabled="rolling === c.id" @click="rollback(c)">
            撤销
          </button>
        </div>
      </div>
    </div>

    <!-- 文件预览 -->
    <div v-if="viewer" class="card">
      <div class="browser-head">
        <h3 class="mono">{{ viewer.path }}</h3>
        <div class="browser-tools">
          <CopyButton
            v-if="!viewer.loading && viewer.kind === 'text' && viewer.text"
            :text="viewer.text"
            label="复制内容"
            variant="chip"
          />
          <CopyButton v-if="!viewer.loading && viewer.path" :text="viewer.path" label="复制路径" variant="chip" />
          <button class="btn sm" @click="closeViewer">关闭</button>
        </div>
      </div>
      <div v-if="viewer.loading" class="empty-tip">读取中…</div>
      <div v-else-if="viewer.error" class="notice error">{{ viewer.error }}</div>
      <div v-else-if="viewer.kind === 'image'" class="viewer-media">
        <img :src="viewer.url" alt="预览" />
      </div>
      <div v-else-if="viewer.kind === 'pdf'" class="viewer-media">
        <iframe :src="viewer.url" class="viewer-frame"></iframe>
      </div>
      <div v-else-if="viewer.kind === 'text'" class="viewer-text">
        <div v-if="viewer.truncated" class="res-trunc">文件较大，仅显示前 200 KB</div>
        <pre>{{ viewer.text }}</pre>
      </div>
      <div v-else class="empty-tip">这个格式暂不支持界面内预览，可以下载后用本机程序打开。</div>
    </div>
  </div>
</template>

<script setup>
import { ref, reactive, computed, onMounted, onBeforeUnmount } from 'vue'
import { api, fetchBlob, uploadFile } from '../api/client'
import AppIcon from '../components/AppIcon.vue'
import CopyButton from '../components/CopyButton.vue'

const TEXT_EXT = new Set([
  'txt', 'md', 'markdown', 'csv', 'tsv', 'json', 'jsonl', 'yaml', 'yml', 'toml', 'ini', 'log', 'xml',
  'html', 'htm', 'css', 'js', 'mjs', 'ts', 'tsx', 'jsx', 'vue', 'py', 'sql', 'sh', 'bat', 'ps1', 'java', 'go', 'rs', 'c', 'h', 'cpp'
])

const cfg = reactive({ root: '', extra_roots: [] })
const extraText = ref('')
const savingCfg = ref(false)
const notice = reactive({ text: '', type: 'info' })

const curPath = ref('.')
const entries = ref([])
const truncated = ref(false)
const loadingDir = ref(false)
const showHidden = ref(false)
const wsDrag = ref(false)
const kbBusy = ref('')
const changes = ref([])
const rolling = ref(null)
const viewer = ref(null)

const crumbs = computed(() => {
  const parts = curPath.value === '.' ? [] : curPath.value.split('/').filter(Boolean)
  const out = [{ name: '工作区', path: '.' }]
  let acc = ''
  for (const p of parts) {
    acc = acc ? `${acc}/${p}` : p
    out.push({ name: p, path: acc })
  }
  return out
})

function say(text, type = 'info') {
  notice.text = text
  notice.type = type
  if (text) setTimeout(() => { if (notice.text === text) notice.text = '' }, 4000)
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
  if (Number.isNaN(d.getTime())) return iso
  return d.toLocaleString('zh-CN', { hour12: false })
}

function extOf(name) {
  const i = name.lastIndexOf('.')
  return i >= 0 ? name.slice(i + 1).toLowerCase() : ''
}

async function loadConfig() {
  try {
    const res = await api.get('/workspace/config')
    cfg.root = res.root
    cfg.extra_roots = res.extra_roots || []
    extraText.value = cfg.extra_roots.join('\n')
  } catch (e) {
    say(e.message || String(e), 'error')
  }
}

async function saveConfig() {
  savingCfg.value = true
  try {
    const extra = extraText.value.split('\n').map((s) => s.trim()).filter(Boolean)
    const res = await api.put('/workspace/config', { root: cfg.root.trim(), extra_roots: extra })
    cfg.root = res.root
    cfg.extra_roots = res.extra_roots || []
    say('目录配置已保存', 'success')
    await loadDir('.')
  } catch (e) {
    say(e.message || String(e), 'error')
  } finally {
    savingCfg.value = false
  }
}

async function loadDir(path) {
  loadingDir.value = true
  try {
    const qs = new URLSearchParams({ path: path || '.', depth: '1', show_hidden: showHidden.value ? 'true' : 'false' })
    const res = await api.get(`/workspace/list?${qs.toString()}`)
    curPath.value = res.path || '.'
    entries.value = res.entries || []
    truncated.value = !!res.truncated
  } catch (e) {
    say(e.message || String(e), 'error')
  } finally {
    loadingDir.value = false
  }
}

function goUp() {
  if (curPath.value === '.') return
  const parts = curPath.value.split('/')
  parts.pop()
  loadDir(parts.length ? parts.join('/') : '.')
}

async function loadChanges() {
  try {
    changes.value = await api.get('/changes?active=true')
  } catch (e) {
    say(e.message || String(e), 'error')
  }
}

async function rollback(c) {
  rolling.value = c.id
  try {
    await api.post(`/changes/${c.id}/rollback`)
    say(`已撤销对 ${c.path} 的改动`, 'success')
    await Promise.all([loadChanges(), loadDir(curPath.value)])
  } catch (e) {
    say(e.message || String(e), 'error')
  } finally {
    rolling.value = null
  }
}

function closeViewer() {
  if (viewer.value && viewer.value.url) URL.revokeObjectURL(viewer.value.url)
  viewer.value = null
}

function decodeText(buf) {
  // 先严格按 UTF-8 解码；失败再回退到 GB18030（兼容 GBK / GB2312 的中文文本）
  try {
    return new TextDecoder('utf-8', { fatal: true }).decode(buf)
  } catch (e) {
    try {
      return new TextDecoder('gb18030').decode(buf)
    } catch (e2) {
      return new TextDecoder('utf-8').decode(buf)
    }
  }
}

async function openFile(e) {
  closeViewer()
  viewer.value = { path: e.path, loading: true, kind: '', text: '', url: '', error: '', truncated: false }
  try {
    const blob = await fetchBlob(`/workspace/file?path=${encodeURIComponent(e.path)}`)
    const ext = extOf(e.name)
    if (['png', 'jpg', 'jpeg', 'gif', 'webp', 'bmp', 'svg'].includes(ext)) {
      viewer.value.kind = 'image'
      viewer.value.url = URL.createObjectURL(blob)
    } else if (ext === 'pdf') {
      viewer.value.kind = 'pdf'
      viewer.value.url = URL.createObjectURL(blob)
    } else if (TEXT_EXT.has(ext) || blob.type.startsWith('text/')) {
      viewer.value.kind = 'text'
      const buf = await blob.arrayBuffer()
      viewer.value.truncated = buf.byteLength > 200 * 1024
      const slice = buf.slice(0, 200 * 1024)
      viewer.value.text = decodeText(slice)
    } else {
      viewer.value.kind = 'other'
    }
    viewer.value.loading = false
  } catch (err) {
    viewer.value.loading = false
    viewer.value.error = err.message || String(err)
  }
}

function download(e) {
  // 带鉴权的文件请求不能用裸链接，先取 blob 再触发下载
  fetchBlob(`/workspace/file?path=${encodeURIComponent(e.path)}`)
    .then((blob) => {
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = e.name
      a.click()
      setTimeout(() => URL.revokeObjectURL(url), 5000)
    })
    .catch((err) => say(err.message || String(err), 'error'))
}

async function addToKb(e) {
  kbBusy.value = e.path
  try {
    const res = await api.post('/kb/documents/from-workspace', { path: e.path })
    say(`已加入知识库：${res.name}（${res.chunk_count} 个片段）`, 'success')
  } catch (err) {
    say(err.message || String(err), 'error')
  } finally {
    kbBusy.value = ''
  }
}

async function uploadOne(file) {
  if (!file) return
  try {
    const target = curPath.value === '.' ? file.name : `${curPath.value}/${file.name}`
    const res = await uploadFile('/workspace/upload', file, { path: target })
    say(res.overwrote ? `已覆盖写入 ${res.path}（可撤销）` : `已上传 ${res.path}`, 'success')
    await Promise.all([loadDir(curPath.value), loadChanges()])
  } catch (err) {
    say(err.message || String(err), 'error')
  }
}

async function uploadToWorkspace(ev) {
  const file = ev.target.files && ev.target.files[0]
  ev.target.value = ''
  if (!file) return
  await uploadOne(file)
}

async function onDropWs(ev) {
  wsDrag.value = false
  const file = ev.dataTransfer && ev.dataTransfer.files && ev.dataTransfer.files[0]
  if (file) await uploadOne(file)
}

onMounted(async () => {
  await loadConfig()
  await Promise.all([loadDir('.'), loadChanges()])
})

onBeforeUnmount(() => {
  if (viewer.value && viewer.value.url) URL.revokeObjectURL(viewer.value.url)
})
</script>
