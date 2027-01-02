<template>
  <div class="tool-result">
    <!-- 计划卡片 -->
    <div v-if="isPlan && plan" class="plan-card">
      <div class="plan-head">
        <div class="plan-goal">
          <AppIcon name="plan" :stroke-width="1.8" />
          <span>{{ plan.goal }}</span>
        </div>
        <span class="plan-status" :class="plan.status">{{ planStatusText }}</span>
      </div>
      <ol class="plan-steps">
        <li v-for="(s, i) in plan.steps" :key="i" :class="s.status">
          <span class="plan-dot">
            <AppIcon :name="planIcon(s.status)" :stroke-width="2.2" />
          </span>
          <div class="plan-step-main">
            <div class="plan-step-text">{{ s.text }}</div>
            <div v-if="s.note" class="plan-step-note">{{ s.note }}</div>
          </div>
          <span class="plan-step-state">{{ stepLabel(s.status) }}<template v-if="s.est_lo"> · 约 {{ estRange(s.est_lo, s.est_hi) }}</template></span>
        </li>
      </ol>
      <div class="plan-foot">
        <span class="plan-progress">
          已完成 {{ doneCount }} / {{ plan.steps.length }} 步
          <template v-if="plan.estimate"> · 预计 {{ plan.estimate.text }}<em class="est-tag">估算</em></template>
          <template v-if="plan.status !== 'active' && plan.elapsed_seconds != null"> · 实际 {{ fmtElapsed(plan.elapsed_seconds) }}</template>
        </span>
        <button v-if="canResume" class="btn sm primary" @click.stop.prevent="$emit('resume-plan')">
          <AppIcon name="play" :stroke-width="2" /> 继续执行未完成步骤
        </button>
      </div>
    </div>

    <template v-else-if="env">
      <div v-if="!env.ok" class="res-error">
        <AppIcon name="alert" :stroke-width="2" />
        <span>{{ env.error || env.summary }}</span>
        <span v-if="env.code" class="res-code">{{ env.code }}</span>
      </div>

      <!-- 列目录 -->
      <div v-if="data.entries" class="res-block">
        <div class="res-meta-line">
          <span class="res-chip">路径 {{ data.path }}</span>
          <span class="res-chip">{{ data.count }} 项</span>
        </div>
        <div class="res-scroll">
          <table class="res-table">
            <thead>
              <tr><th>名称</th><th>类型</th><th>大小</th><th>修改时间</th></tr>
            </thead>
            <tbody>
              <tr v-for="e in data.entries" :key="e.path">
                <td><span class="res-path">{{ e.path }}</span></td>
                <td>{{ e.type === 'dir' ? '目录' : '文件' }}</td>
                <td>{{ e.size == null ? '—' : formatSize(e.size) }}</td>
                <td>{{ formatTime(e.mtime) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>

      <!-- 读取文件 / 文档 -->
      <div v-if="isRead" class="res-block">
        <div class="res-meta-line">
          <span class="res-chip">{{ data.path }}</span>
          <span class="res-chip">{{ data.kind || 'text' }}</span>
          <span v-if="data.size != null" class="res-chip">{{ formatSize(data.size) }}</span>
          <span v-if="data.total_lines" class="res-chip">{{ data.total_lines }} 行<template v-if="data.start_line">（显示 {{ data.start_line }}-{{ data.end_line }}）</template></span>
          <span v-if="data.width" class="res-chip">{{ data.width }}×{{ data.height }}</span>
          <span v-if="data.encoding" class="res-chip">{{ data.encoding }}</span>
          <span v-if="env.truncated" class="res-chip warn">内容已截断</span>
          <span class="res-meta-copy"><CopyButton :text="data.content || data.path || ''" variant="mini" title="复制文件内容" /></span>
        </div>
        <div v-if="data.sheets && data.sheets.length" class="res-sheets">
          <span v-for="s in data.sheets" :key="s.name" class="res-sheet">{{ s.name }} · {{ s.rows }}×{{ s.cols }}</span>
        </div>
        <div v-if="data.content" class="res-pre-wrap">
          <CopyButton :text="data.content" variant="mini" title="复制文件内容" />
          <pre class="res-pre">{{ data.content }}</pre>
        </div>
        <div v-else-if="data.kind === 'image'" class="res-hint">图片的像素内容无法用文本读取，可到工作区预览。</div>
      </div>

      <!-- 搜索（文件 / 知识库） -->
      <div v-if="data.hits" class="res-block">
        <div v-if="!data.hits.length" class="res-hint">没有命中。</div>
        <div v-for="(h, i) in data.hits" :key="i" class="res-hit">
          <div class="res-hit-head">
            <span class="res-path">{{ h.path }}</span>
            <span class="res-chip">第 {{ h.line }} 行</span>
            <span v-if="h.match === 'name'" class="res-chip">文件名匹配</span>
            <span class="res-hit-copy"><CopyButton :text="h.text" variant="mini" title="复制这段命中内容" /></span>
          </div>
          <div class="res-hit-text">{{ h.text }}</div>
        </div>
      </div>
      <div v-if="data.results && Array.isArray(data.results) && !data.entries" class="res-block">
        <div v-if="!data.results.length" class="res-hint">{{ env.summary }}</div>
        <div v-for="r in data.results" :key="r.n" class="res-hit">
          <div class="res-hit-head">
            <span class="res-cite">[{{ r.n }}]</span>
            <span class="res-path">{{ r.doc }}</span>
            <span class="res-chip">第 {{ r.chunk }} 段</span>
            <span v-if="r.score != null" class="res-chip">相关度 {{ r.score }}</span>
            <span class="res-hit-copy"><CopyButton :text="r.text" variant="mini" title="复制这段片段" /></span>
          </div>
          <div class="res-hit-text">{{ r.text }}</div>
        </div>
      </div>

      <!-- 写文件 / 删除 / 移动 -->
      <div v-if="data.change_id != null" class="res-block">
        <div class="res-meta-line">
          <span class="res-chip strong">{{ opLabel }}</span>
          <span v-if="data.path" class="res-chip">{{ data.path }}</span>
          <span v-if="data.dst && data.src" class="res-chip">{{ data.src }} → {{ data.dst }}</span>
          <span v-if="data.size != null" class="res-chip">{{ formatSize(data.size) }}</span>
          <span v-if="data.mtime" class="res-chip">修改于 {{ formatTime(data.mtime) }}</span>
          <span v-if="data.operation" class="res-chip">{{ data.operation }}</span>
        </div>
        <div class="res-actions">
          <button v-if="!rolled" class="btn sm" @click.stop.prevent="$emit('undo', data.change_id)">
            <AppIcon name="undo" :stroke-width="2" /> 撤销这次改动
          </button>
          <span v-else class="res-chip ok">已撤销</span>
        </div>
      </div>

      <!-- 交付物 / 截图预览 -->
      <div v-if="artifactInfo" class="res-block">
        <div class="artifact-card">
          <span class="artifact-ico"><AppIcon :name="artifactIcon" :stroke-width="1.8" /></span>
          <div class="artifact-main">
            <div class="artifact-title">{{ artifactInfo.title || artifactInfo.path }}</div>
            <div class="artifact-sub">{{ artifactInfo.path }}<template v-if="artifactInfo.size"> · {{ formatSize(artifactInfo.size) }}</template></div>
          </div>
          <div class="artifact-actions">
            <button v-if="canOpenLocal" class="btn sm primary" :disabled="actionBusy" title="用本机默认程序打开" @click.stop.prevent="openLocal">
              <AppIcon name="appWindow" :stroke-width="1.8" /> 用本机程序打开
            </button>
            <button v-if="canReveal" class="btn sm" :disabled="actionBusy" title="在文件夹中显示" @click.stop.prevent="reveal">
              <AppIcon name="folder" :stroke-width="1.8" /> 打开所在文件夹
            </button>
            <button class="btn sm" :disabled="actionBusy" title="下载原文件" @click.stop.prevent="download">
              <AppIcon name="arrowDown" :stroke-width="1.8" /> 下载
            </button>
            <button class="icon-btn" title="界面内预览" @click.stop.prevent="$emit('preview', artifactInfo)">
              <AppIcon name="eye" :stroke-width="1.8" />
            </button>
          </div>
        </div>
        <div v-if="actionError" class="artifact-action-error">{{ actionError }}</div>
      </div>

      <!-- 命令执行 -->
      <div v-if="tc.name === 'shell_exec' && (data.command || env.error)" class="res-block">
        <div class="res-cmd-wrap">
          <div class="res-cmd"><span class="res-cmd-sign">$</span> {{ data.command || tc.args.command }}</div>
          <CopyButton :text="data.command || tc.args.command || ''" variant="mini" title="复制命令" />
        </div>
        <div v-if="data.command" class="res-meta-line">
          <span class="res-chip">退出码 {{ data.exit_code }}</span>
          <span class="res-chip">工作目录 {{ data.cwd }}</span>
          <span v-if="data.duration_ms != null" class="res-chip">{{ (data.duration_ms / 1000).toFixed(1) }}s</span>
          <span v-if="data.timed_out" class="res-chip warn">超时终止</span>
          <span v-if="data.interrupted" class="res-chip warn">已中断</span>
          <span v-if="env.truncated" class="res-chip warn">输出已截断</span>
        </div>
        <template v-if="data.stdout">
          <div class="res-label">stdout</div>
          <div class="res-pre-wrap">
            <CopyButton :text="data.stdout" variant="mini" title="复制 stdout" />
            <pre class="res-pre">{{ data.stdout }}</pre>
          </div>
        </template>
        <template v-if="data.stderr">
          <div class="res-label">stderr</div>
          <div class="res-pre-wrap">
            <CopyButton :text="data.stderr" variant="mini" title="复制 stderr" />
            <pre class="res-pre err">{{ data.stderr }}</pre>
          </div>
        </template>
      </div>

      <!-- 浏览器文本 -->
      <div v-if="isBrowserTool && (data.text || data.url)" class="res-block">
        <div v-if="data.url" class="res-meta-line">
          <span class="res-chip">{{ data.title || '页面' }}</span>
          <span class="res-path">{{ data.url }}</span>
          <span class="res-meta-copy"><CopyButton :text="data.url" variant="mini" title="复制链接" /></span>
        </div>
        <div v-if="data.text" class="res-pre-wrap">
          <CopyButton :text="data.text" variant="mini" title="复制页面文本" />
          <pre class="res-pre">{{ data.text }}</pre>
        </div>
      </div>

      <!-- 启动应用（app_launch） -->
      <div v-if="tc.name === 'app_launch' && env.ok" class="res-block">
        <div class="res-meta-line">
          <span v-if="data.window_title" class="res-chip">窗口「{{ data.window_title }}」</span>
          <span v-if="data.pid" class="res-chip">pid {{ data.pid }}</span>
          <span v-if="data.elapsed_ms != null" class="res-chip">耗时 {{ fmtMs(data.elapsed_ms) }}</span>
          <span v-if="data.url" class="res-chip res-chip-url">{{ data.url }}</span>
          <span v-if="data.url" class="res-url-copy"><CopyButton :text="data.url" variant="mini" title="复制链接" /></span>
          <span v-if="data.process" class="res-chip">进程 {{ data.process }}</span>
          <span v-if="data.window_found === false" class="res-chip warn">未等到匹配窗口</span>
        </div>
        <div v-if="data.resolved_path" class="res-hint">程序：{{ data.resolved_path }}</div>
      </div>

      <!-- 执行验证（task_verify）：成功/失败都给出可读结论与观测 -->
      <div v-if="tc.name === 'task_verify'" class="res-block">
        <div class="res-meta-line">
          <span class="res-chip" :class="data.verified === true ? 'ok' : 'warn'">{{ data.verified === true ? '验证通过' : '验证未通过' }}</span>
          <span v-if="data.kind" class="res-chip">{{ data.kind }}</span>
          <span v-if="verifyChannel" class="res-chip">{{ verifyChannel }}</span>
          <span v-if="data.elapsed_ms != null" class="res-chip">耗时 {{ fmtMs(data.elapsed_ms) }}</span>
        </div>
        <div v-if="data.reason" class="res-verify-reason">{{ data.reason }}</div>
        <div v-if="verifyObs" class="res-meta-line">
          <span v-for="(t, i) in verifyObs.titles" :key="'vt' + i" class="res-chip">{{ t }}</span>
          <span v-if="verifyObs.matched" class="res-chip">命中 {{ verifyObs.matched }}</span>
          <span v-if="verifyObs.matched_title" class="res-chip">命中标题 {{ verifyObs.matched_title }}</span>
          <span v-if="verifyObs.window" class="res-chip">窗口 {{ verifyObs.window }}</span>
          <span v-if="verifyObs.changed != null" class="res-chip">变化 {{ verifyObs.changed }}</span>
          <span v-if="verifyObs.url" class="res-chip res-chip-url">{{ verifyObs.url }}</span>
          <span v-if="verifyObs.url" class="res-url-copy"><CopyButton :text="verifyObs.url" variant="mini" title="复制链接" /></span>
        </div>
      </div>

      <!-- 通用文本（python_exec / web_search / http_request / calculator 及旧格式） -->
      <div v-if="plainText" class="res-pre-wrap">
        <CopyButton :text="plainText" variant="mini" title="复制输出" />
        <pre class="res-pre">{{ plainText }}</pre>
      </div>

      <div v-if="data.compacted" class="res-block">
        <div class="res-meta-line">
          <span class="res-chip warn">已压缩归档</span>
          <span class="res-chip">原文 {{ data.chars || 0 }} 字符</span>
        </div>
        <div class="res-compacted">{{ env.summary }}</div>
        <div class="res-actions">
          <button class="btn sm" @click.stop.prevent="toggleArchive(data.archive_id)">
            {{ archiveOpen ? '收起原文' : '展开原文' }}
          </button>
          <CopyButton v-if="archiveOpen && archiveText" :text="archiveText" label="复制原文" variant="chip" />
        </div>
        <div v-if="archiveOpen" class="res-pre-wrap">
          <CopyButton :text="archiveText" variant="mini" title="复制原文" />
          <pre class="res-pre archive-pre">{{ archiveLoading ? '加载原文中…' : archiveText }}</pre>
        </div>
      </div>

      <div v-if="!data.compacted && env.truncated && data.archive_id" class="res-actions">
        <button class="btn sm" @click.stop.prevent="toggleArchive(data.archive_id)">
          {{ archiveOpen ? '收起原文' : '展开完整原文' }}
        </button>
        <CopyButton v-if="archiveOpen && archiveText" :text="archiveText" label="复制原文" variant="chip" />
      </div>
      <div v-if="!data.compacted && archiveOpen" class="res-pre-wrap">
        <CopyButton :text="archiveText" variant="mini" title="复制原文" />
        <pre class="res-pre archive-pre">{{ archiveLoading ? '加载原文中…' : archiveText }}</pre>
      </div>

      <div v-if="env.truncated && !data.archive_id" class="res-trunc">输出较长，已被截断（truncated=true）——模型只看到截断后的内容。</div>
    </template>

    <div v-else class="res-pre-wrap">
      <CopyButton :text="tc.output || ''" variant="mini" title="复制输出" />
      <pre class="res-pre">{{ tc.output || '（无输出）' }}</pre>
    </div>

    <details v-if="tc.output" class="res-raw">
      <summary>
        <span>原始输出</span>
        <CopyButton :text="tc.output" label="复制" variant="mini-text" />
      </summary>
      <div class="res-pre-wrap">
        <pre>{{ tc.output }}</pre>
      </div>
    </details>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import AppIcon from './AppIcon.vue'
import CopyButton from './CopyButton.vue'
import { api, fetchBlob } from '../api/client'
import { artifactIcon } from '../utils/icons'

const props = defineProps({
  tc: { type: Object, required: true },
  rolledIds: { type: Object, default: () => new Set() }
})
defineEmits(['preview', 'undo', 'resume-plan'])

const env = computed(() => props.tc.env || null)
const data = computed(() => (env.value && env.value.data) || {})
const plan = computed(() => data.value.plan || null)
const isPlan = computed(() => ['plan_task', 'update_plan'].includes(props.tc.name))

const isRead = computed(() => props.tc.name === 'fs_read' && env.value && env.value.ok)
const isBrowserTool = computed(() => String(props.tc.name || '').startsWith('browser_'))

const verifyChannel = computed(() => {
  const map = { os: '窗口', uia: '元素树', browser: '浏览器地址', screenshot: '截图' }
  return map[data.value.channel] || ''
})
const verifyObs = computed(() => {
  const o = data.value.observed
  if (!o || typeof o !== 'object') return null
  const ratio = typeof o.changed_ratio === 'number' && Number.isFinite(o.changed_ratio) ? o.changed_ratio : null
  const out = {
    titles: Array.isArray(o.titles) ? o.titles.filter((t) => t != null && String(t).trim()).slice(0, 5).map(String) : [],
    matched: o.matched ? String(o.matched) : '',
    matched_title: o.matched_title ? String(o.matched_title) : '',
    window: o.window ? String(o.window) : '',
    changed: ratio == null ? null : `${(ratio * 100).toFixed(2)}%`,
    url: o.url ? String(o.url) : ''
  }
  const has = out.titles.length || out.matched || out.matched_title || out.window || out.changed != null || out.url
  return has ? out : null
})
function fmtMs(ms) {
  const n = Number(ms)
  if (ms == null || !Number.isFinite(n)) return ''
  return n >= 1000 ? `${(n / 1000).toFixed(2)} 秒` : `${Math.round(n)} ms`
}

const actionBusy = ref(false)
const actionError = ref('')
const canOpenLocal = computed(() => !!(window.agentRuntime && window.agentRuntime.openFile))
const canReveal = computed(() => !!(window.agentRuntime && window.agentRuntime.showItem))

const artRaw = computed(() => {
  const d = data.value
  if (!d || !d.preview || !d.preview.id) return null
  return {
    ...d.preview,
    path: d.path || d.preview.path,
    size: d.size || d.preview.size,
    title: d.title || d.preview.title,
    abs_path: d.abs_path || d.preview.abs_path || '',
  }
})

async function resolveAbsPath() {
  const art = artifactInfo.value
  if (!art || !art.id) return ''
  if (art.abs_path) return art.abs_path
  const info = await api.get(`/artifacts/${art.id}/preview`)
  return info.abs_path || ''
}

async function openLocal() {
  if (actionBusy.value || !artifactInfo.value) return
  actionBusy.value = true
  actionError.value = ''
  try {
    const abs = await resolveAbsPath()
    if (!abs) throw new Error('无法定位文件绝对路径')
    const ok = await window.agentRuntime.openFile(abs)
    if (!ok) throw new Error('本机打开失败，请检查文件是否仍存在')
  } catch (e) {
    actionError.value = `打开失败：${e.message || e}`
  } finally {
    actionBusy.value = false
  }
}

async function reveal() {
  if (actionBusy.value || !artifactInfo.value) return
  actionBusy.value = true
  actionError.value = ''
  try {
    const abs = await resolveAbsPath()
    if (!abs) throw new Error('无法定位文件绝对路径')
    const ok = await window.agentRuntime.showItem(abs)
    if (!ok) throw new Error('无法定位到该文件')
  } catch (e) {
    actionError.value = `定位失败：${e.message || e}`
  } finally {
    actionBusy.value = false
  }
}

async function download() {
  const art = artifactInfo.value
  if (actionBusy.value || !art || !art.id) return
  actionBusy.value = true
  actionError.value = ''
  try {
    const blob = await fetchBlob(`/artifacts/${art.id}/file`)
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = art.title || art.path || 'artifact'
    document.body.appendChild(a)
    a.click()
    a.remove()
    setTimeout(() => URL.revokeObjectURL(url), 5000)
  } catch (e) {
    actionError.value = `下载失败：${e.message || e}`
  } finally {
    actionBusy.value = false
  }
}
const artifactInfo = computed(() => {
  const a = artRaw.value
  if (!a) return null
  return a
})

const plainText = computed(() => {
  const d = data.value
  if (!env.value) return ''
  if (props.tc.name === 'python_exec') {
    const parts = []
    if (d.stdout) parts.push(d.stdout)
    if (d.stderr) parts.push('[stderr]\n' + d.stderr)
    if (d.exit_code != null) parts.push('exit_code=' + d.exit_code)
    return parts.join('\n') || env.value.summary
  }
  if (['web_search', 'http_request', 'calculator'].includes(props.tc.name)) {
    if (d && typeof d.text === 'string' && d.text) return d.text
    if (props.tc.name === 'calculator') return env.value.summary
    return env.value.summary
  }
  if (props.tc.name === 'remember' && d.content) return env.value.summary
  if (props.tc.name === 'kb_search' && !d.results) return env.value.summary
  if (isBrowserTool.value && !d.text && !d.url) return env.value.summary
  return ''
})

const rolled = computed(() => {
  const cid = data.value.change_id
  if (props.tc.rolledBack) return true
  if (cid == null) return false
  return props.rolledIds && typeof props.rolledIds.has === 'function' && props.rolledIds.has(cid)
})

const opLabel = computed(() => {
  const map = { write: '已覆盖', create: '已创建', append: '已追加', delete: '已删除', delete_dir: '已删除目录', move: '已移动' }
  return map[data.value.operation || data.value.kind] || data.value.operation || '已写入'
})

const planStatusText = computed(() => {
  const map = { active: '进行中', done: '已完成', failed: '未完成', abandoned: '已放弃' }
  return map[plan.value && plan.value.status] || '进行中'
})
const doneCount = computed(() => {
  if (!plan.value) return 0
  return plan.value.steps.filter((s) => ['done', 'skipped', 'revised'].includes(s.status)).length
})
const canResume = computed(() => {
  const p = plan.value
  return !!(p && p.status === 'active' && p.steps.some((s) => s.status === 'pending' || s.status === 'doing'))
})
function stepLabel(s) {
  return { pending: '待执行', doing: '进行中', done: '完成', failed: '失败', skipped: '跳过', revised: '已换方案' }[s] || s
}
function planIcon(s) {
  if (s === 'done') return 'check'
  if (s === 'failed') return 'alert'
  if (s === 'revised') return 'undo'
  if (s === 'doing') return 'play'
  return 'chevron'
}

const archiveOpen = ref(false)
const archiveLoading = ref(false)
const archiveText = ref('')
async function toggleArchive(archiveId) {
  if (!archiveId) return
  if (archiveOpen.value) {
    archiveOpen.value = false
    return
  }
  archiveOpen.value = true
  if (archiveText.value) return
  archiveLoading.value = true
  try {
    const res = await api.get(`/archives/${archiveId}`)
    archiveText.value = res.content || '（原文为空）'
  } catch (e) {
    archiveText.value = `加载失败：${e.message || e}`
  } finally {
    archiveLoading.value = false
  }
}
function estRange(lo, hi) {
  const fmt = (s) => (s >= 60 ? `${Math.round(s / 60)} 分钟` : `${s}s`)
  return hi <= 60 ? `${lo}-${hi}s` : `${fmt(lo)}-${fmt(hi)}`
}
function fmtElapsed(sec) {
  if (sec == null) return ''
  if (sec < 60) return `${Math.max(1, Math.round(sec))} 秒`
  const m = Math.floor(sec / 60)
  const s = Math.round(sec % 60)
  return s ? `${m} 分 ${s} 秒` : `${m} 分钟`
}

function formatSize(n) {
  if (n == null) return ''
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`
  return `${(n / 1024 / 1024).toFixed(1)} MB`
}
function formatTime(iso) {
  if (!iso) return ''
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return String(iso).slice(0, 19).replace('T', ' ')
  const p = (x) => String(x).padStart(2, '0')
  return `${d.getMonth() + 1}/${d.getDate()} ${p(d.getHours())}:${p(d.getMinutes())}`
}
</script>
