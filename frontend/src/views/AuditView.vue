<template>
  <div class="page">
    <header class="page-head">
      <h2>审计</h2>
      <p class="page-sub">每一次文件读写、命令执行、浏览器操作和产物生成都会留痕；写入类改动可以从这里直接撤销。</p>
    </header>

    <div v-if="notice.text" class="notice" :class="notice.type">{{ notice.text }}</div>

    <div class="card">
      <div class="browser-head">
        <h3>工具调用日志（{{ rows.length }}）</h3>
        <div class="browser-tools">
          <AppSelect
            v-model="toolFilter"
            :options="toolOptions"
            mini
            placeholder="全部工具"
            @change="loadAudit"
          />
          <AppSelect
            v-model="limit"
            :options="LIMIT_OPTIONS"
            mini
            @change="loadAudit"
          />
          <button class="btn sm" @click="refreshAll">刷新</button>
        </div>
      </div>

      <div v-if="loadingAudit" class="empty-tip">加载中…</div>
      <div v-else-if="rows.length === 0" class="empty-tip">还没有审计记录。让 Agent 读写一个文件或跑一条命令后再回来看看。</div>
      <table v-else class="file-table audit-table">
        <thead>
          <tr>
            <th class="col-time">时间</th>
            <th>工具</th>
            <th>动作</th>
            <th>目标</th>
            <th class="col-res">结果</th>
            <th>摘要</th>
            <th class="col-ops"></th>
          </tr>
        </thead>
        <tbody>
          <template v-for="r in rows" :key="r.id">
            <tr :class="{ 'audit-fail': !r.ok }">
              <td class="col-time">{{ fmtTime(r.created_at) }}</td>
              <td><span class="tag">{{ r.tool }}</span></td>
              <td>{{ r.action }}</td>
              <td class="mono ellipsis" :title="r.target">{{ r.target || '—' }}</td>
              <td class="col-res">
                <span class="tag" :class="r.ok ? 'ok' : 'warn'">{{ r.ok ? '成功' : '失败' }}</span>
              </td>
              <td class="ellipsis" :title="r.summary">{{ r.summary }}</td>
              <td class="col-ops">
                <button v-if="hasDetail(r)" class="link-btn" @click="toggle(r)">{{ expanded === r.id ? '收起' : '详情' }}</button>
              </td>
            </tr>
            <tr v-if="expanded === r.id" class="audit-detail-row">
              <td colspan="7">
                <div class="res-pre-wrap">
                  <CopyButton :text="pretty(r.detail)" variant="mini" title="复制详情" />
                  <pre class="res-pre">{{ pretty(r.detail) }}</pre>
                </div>
              </td>
            </tr>
          </template>
        </tbody>
      </table>
    </div>

    <div class="card">
      <div class="browser-head">
        <h3>文件改动（{{ changes.length }}）</h3>
        <label class="check sm"><input v-model="onlyActive" type="checkbox" @change="loadChanges" /> 只看未撤销</label>
      </div>
      <div v-if="changes.length === 0" class="empty-tip">还没有文件改动记录。</div>
      <div v-for="c in changes" :key="c.id" class="config-row">
        <div class="config-main">
          <div class="config-name">
            <span class="tag">{{ c.tool }}</span>
            <span class="tag" :class="{ warn: c.rolled_back }">{{ c.rolled_back ? '已撤销' : c.kind }}</span>
            <span class="mono">{{ c.path }}</span>
            <span v-if="c.new_path" class="mono">→ {{ c.new_path }}</span>
          </div>
          <div class="config-meta">
            {{ fmtTime(c.created_at) }}
            <span v-if="!c.backup && !c.rolled_back" class="tag warn">无备份，无法撤销</span>
            <span v-if="c.rolled_back && c.rolled_back_at"> · 撤销于 {{ fmtTime(c.rolled_back_at) }}</span>
            <span v-if="c.note"> · {{ c.note }}</span>
          </div>
        </div>
        <div class="config-actions">
          <button v-if="!c.rolled_back && c.backup" class="btn sm danger" :disabled="rolling === c.id" @click="rollback(c)">
            {{ rolling === c.id ? '撤销中…' : '撤销' }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref, reactive, computed, onMounted } from 'vue'
import { api } from '../api/client'
import CopyButton from '../components/CopyButton.vue'
import AppSelect from '../components/AppSelect.vue'

const LIMIT_OPTIONS = [
  { value: 50, label: '最近 50 条' },
  { value: 100, label: '最近 100 条' },
  { value: 300, label: '最近 300 条' }
]

const TOOL_OPTIONS = [
  'fs_list', 'fs_read', 'fs_search', 'fs_write', 'fs_delete', 'fs_move',
  'shell_exec', 'python_exec',
  'browser_open', 'browser_click', 'browser_type', 'browser_screenshot', 'browser_extract',
  'create_artifact', 'artifact', 'workspace_upload',
  'kb_search', 'remember', 'task_memory', 'plan_task'
]

const rows = ref([])
const changes = ref([])
const loadingAudit = ref(true)
const toolFilter = ref('')
const toolOptions = computed(() => [{ value: '', label: '全部工具' }, ...TOOL_OPTIONS.map((t) => ({ value: t, label: t }))])
const limit = ref(100)
const onlyActive = ref(true)
const expanded = ref(null)
const rolling = ref(null)
const notice = reactive({ text: '', type: 'info' })

function say(text, type = 'info') {
  notice.text = text
  notice.type = type
  if (text) setTimeout(() => { if (notice.text === text) notice.text = '' }, 4000)
}

function fmtTime(iso) {
  if (!iso) return '—'
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString('zh-CN', { hour12: false })
}

function hasDetail(r) {
  return r.detail && typeof r.detail === 'object' && Object.keys(r.detail).length > 0
}

function pretty(obj) {
  try {
    return JSON.stringify(obj, null, 2)
  } catch (e) {
    return String(obj)
  }
}

function toggle(r) {
  expanded.value = expanded.value === r.id ? null : r.id
}

async function loadAudit() {
  loadingAudit.value = true
  try {
    const qs = new URLSearchParams({ limit: String(limit.value) })
    if (toolFilter.value) qs.set('tool', toolFilter.value)
    rows.value = await api.get(`/audit?${qs.toString()}`)
  } catch (e) {
    say(e.message || String(e), 'error')
  } finally {
    loadingAudit.value = false
  }
}

async function loadChanges() {
  try {
    const qs = onlyActive.value ? '?active=true' : ''
    changes.value = await api.get(`/changes${qs}`)
  } catch (e) {
    say(e.message || String(e), 'error')
  }
}

function refreshAll() {
  expanded.value = null
  loadAudit()
  loadChanges()
}

async function rollback(c) {
  rolling.value = c.id
  try {
    const res = await api.post(`/changes/${c.id}/rollback`)
    say(res.message || `已撤销对 ${c.path} 的改动`, 'success')
    await refreshAll()
  } catch (e) {
    say(e.message || String(e), 'error')
  } finally {
    rolling.value = null
  }
}

onMounted(() => {
  loadAudit()
  loadChanges()
})
</script>
