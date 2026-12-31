<template>
  <div class="page">
    <header class="page-head">
      <h2>工作流</h2>
      <p class="page-sub">
        把一次成功的多步任务固化成可复用的流程：参数用 {参数名} 写在步骤里，运行时会逐个请求并依次执行。
      </p>
    </header>

    <div v-if="notice.text" class="notice" :class="notice.type">{{ notice.text }}</div>

    <div class="wf-view-tabs" data-anchor="workflows">
      <button class="wf-view-tab" :class="{ active: view === 'list' }" @click="switchView('list')">步骤列表</button>
      <button class="wf-view-tab" :class="{ active: view === 'canvas' }" @click="switchView('canvas')">画布视图</button>
      <span class="wf-view-hint">同一个工作流，两种编辑方式：列表适合快速写步骤，画布适合拖节点连线</span>
    </div>

    <CanvasView v-if="view === 'canvas'" embedded data-anchor="canvas" />

    <div v-else class="card">
      <div class="browser-head">
        <h3>全部工作流（{{ workflows.length }}）</h3>
        <div class="browser-tools">
          <button class="btn sm" @click="load">刷新</button>
          <button class="btn primary sm" @click="openCreate">新建工作流</button>
        </div>
      </div>
      <div v-if="loading" class="empty-tip">加载中…</div>
      <div v-else-if="workflows.length === 0" class="empty-tip">
        还没有工作流。可以在对话里点「存为工作流」把一次成功的流程存下来，或在这里手动新建。
      </div>
      <div v-for="w in workflows" :key="w.id" class="wf-card">
        <div class="wf-main">
          <div class="config-name">
            {{ w.name }}
            <span class="tag">{{ w.steps.length }} 步</span>
            <span v-if="w.params.length" class="tag">{{ w.params.length }} 个参数</span>
          </div>
          <div v-if="w.description" class="config-meta">{{ w.description }}</div>
          <div v-if="w.params.length" class="wf-chips">
            <span v-for="p in w.params" :key="p" class="tag">&#123;{{ p }}&#125;</span>
          </div>
          <div v-if="(w.skills || []).length" class="wf-chips">
            <span v-for="s in w.skills" :key="s" class="tag skill-tag-prompt">技能 · {{ s }}</span>
          </div>
          <ol class="wf-steps">
            <li v-for="(s, i) in w.steps.slice(0, 4)" :key="i">{{ s }}</li>
            <li v-if="w.steps.length > 4" class="wf-more">… 还有 {{ w.steps.length - 4 }} 步</li>
          </ol>
        </div>
        <div class="wf-actions">
          <button class="btn primary sm" :disabled="!w.steps.length" @click="openRun(w)">运行</button>
          <button class="btn sm" @click="openEdit(w)">编辑</button>
          <button class="btn sm" @click="toCanvas(w)">画布</button>
          <button class="btn sm danger" @click="remove(w)">删除</button>
        </div>
      </div>
    </div>

    <!-- 编辑弹窗 -->
    <div v-if="editor.open" class="modal-mask" @click.self="editor.open = false">
      <div class="modal-card">
        <div class="modal-head">
          <h3>{{ editor.id ? '编辑工作流' : '新建工作流' }}</h3>
          <button class="icon-btn" @click="editor.open = false"><AppIcon name="close" /></button>
        </div>
        <div class="modal-field">
          <label>名称</label>
          <input v-model="editor.name" placeholder="例如：销售报表生成" maxlength="120" />
        </div>
        <div class="modal-field">
          <label>说明（可选）</label>
          <input v-model="editor.description" placeholder="这个流程是做什么的" maxlength="1000" />
        </div>
        <div class="modal-field">
          <label>参数（逗号或换行分隔）</label>
          <input v-model="editor.params" placeholder="例如：文件, 区域字段" />
          <div class="modal-sub">
            步骤里写 {参数名} 作占位符，运行时替换成用户填的值；写 {参数名=默认值} 可给默认值（运行时留空即用默认值）。
          </div>
        </div>
        <div class="modal-field">
          <label>步骤（每行一步，按顺序依次发给 Agent）</label>
          <textarea v-model="editor.steps" rows="8" placeholder="读取工作区里的 {文件=销售表.xlsx}&#10;按 {区域字段=区域} 汇总并写出分析脚本&#10;生成一份带图表的 pptx 报告并说明文件路径"></textarea>
          <div class="modal-sub">
            每步一句话、动词开头，写清做什么和产出什么；后面的步骤可以直接沿用前面步骤的成果，不需要重复说明。
          </div>
        </div>
        <div class="modal-field">
          <label>涉及工具（可选，仅作说明）</label>
          <div class="tool-pick">
            <label v-for="t in toolNames" :key="t" class="check sm">
              <input v-model="editor.tools" type="checkbox" :value="t" /> {{ t }}
            </label>
          </div>
        </div>
        <div class="modal-foot">
          <button class="btn" @click="editor.open = false">取消</button>
          <button class="btn primary" :disabled="editor.saving" @click="save">
            {{ editor.saving ? '保存中…' : '保存' }}
          </button>
        </div>
      </div>
    </div>

    <!-- 运行弹窗 -->
    <div v-if="runner.open" class="modal-mask" @click.self="runner.open = false">
      <div class="modal-card">
        <div class="modal-head">
          <h3>运行：{{ runner.workflow && runner.workflow.name }}</h3>
          <button class="icon-btn" @click="runner.open = false"><AppIcon name="close" /></button>
        </div>
        <div v-if="!runner.workflow.params.length" class="modal-sub">这个工作流没有参数，直接运行即可。</div>
        <div v-for="p in (runner.workflow ? runner.workflow.params : [])" :key="p" class="modal-field">
          <label>&#123;{{ p }}&#125;</label>
          <input v-model="runner.values[p]" :placeholder="defaultOf(p) ? `留空使用默认值：${defaultOf(p)}` : `填写 ${p}`" />
        </div>
        <div v-if="runner.workflow && runner.workflow.steps.length" class="wf-preview">
          <div class="modal-sub">将依次执行：</div>
          <ol class="wf-steps">
            <li v-for="(s, i) in runner.workflow.steps" :key="i">{{ renderStep(s) }}</li>
          </ol>
        </div>
        <div class="modal-foot">
          <button class="btn" @click="runner.open = false">取消</button>
          <button class="btn primary" :disabled="runner.busy" @click="run">
            {{ runner.busy ? '创建中…' : '开始运行' }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref, reactive, onMounted, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api } from '../api/client'
import AppIcon from '../components/AppIcon.vue'
import CanvasView from './CanvasView.vue'
import { confirmDialog } from '../utils/confirm'
import { uiNavigate, uiRefresh } from '../utils/setupBus'

const router = useRouter()
const route = useRoute()
const view = ref(route.query.view === 'canvas' ? 'canvas' : 'list')

function switchView(next) {
  view.value = next
  const q = { ...route.query }
  if (next === 'canvas') q.view = 'canvas'
  else delete q.view
  router.replace({ path: '/workflows', query: q })
}
const workflows = ref([])
const toolNames = ref([])
const loading = ref(true)
const notice = reactive({ text: '', type: 'info' })

const editor = reactive({ open: false, id: '', name: '', description: '', params: '', steps: '', tools: [], saving: false })
const runner = reactive({ open: false, workflow: null, values: {}, busy: false })

function say(text, type = 'info') {
  notice.text = text
  notice.type = type
  if (text) setTimeout(() => { if (notice.text === text) notice.text = '' }, 5000)
}

function splitList(raw) {
  return String(raw || '')
    .split(/[,，\n]/)
    .map((s) => s.trim())
    .filter(Boolean)
}

async function load() {
  loading.value = true
  try {
    workflows.value = await api.get('/workflows')
  } catch (e) {
    say(e.message || String(e), 'error')
  } finally {
    loading.value = false
  }
}

async function loadTools() {
  try {
    const list = await api.get('/tools')
    toolNames.value = list.map((t) => t.name)
  } catch (e) {
    toolNames.value = []
  }
}

function openCreate() {
  Object.assign(editor, { open: true, id: '', name: '', description: '', params: '', steps: '', tools: [], saving: false })
}

function openEdit(w) {
  Object.assign(editor, {
    open: true,
    id: w.id,
    name: w.name,
    description: w.description || '',
    params: (w.params || []).join(', '),
    steps: (w.steps || []).join('\n'),
    tools: [...(w.tools || [])],
    saving: false
  })
}

async function save() {
  if (!editor.name.trim()) {
    say('名称不能为空', 'error')
    return
  }
  const steps = editor.steps.split('\n').map((s) => s.trim()).filter(Boolean)
  if (!steps.length) {
    say('至少写一个步骤', 'error')
    return
  }
  editor.saving = true
  try {
    const body = {
      name: editor.name.trim(),
      description: editor.description.trim(),
      params: splitList(editor.params),
      steps,
      tools: editor.tools,
      graph: {}
    }
    if (editor.id) {
      await api.put(`/workflows/${editor.id}`, body)
      say('已保存', 'success')
    } else {
      await api.post('/workflows', body)
      say('已创建工作流', 'success')
    }
    editor.open = false
    await load()
  } catch (e) {
    say(e.message || String(e), 'error')
  } finally {
    editor.saving = false
  }
}

function openRun(w) {
  if (!w.steps.length) {
    say('这个工作流还没有步骤', 'error')
    return
  }
  const values = {}
  for (const p of w.params || []) values[p] = (w.param_defaults && w.param_defaults[p]) || ''
  Object.assign(runner, { open: true, workflow: w, values, busy: false })
}

function defaultOf(p) {
  const w = runner.workflow
  if (!w || !w.param_defaults) return ''
  const v = w.param_defaults[p]
  return v == null ? '' : String(v)
}

function renderStep(step) {
  return String(step || '').replace(/\{([^\W\d]\w*)(?:=([^{}\n]*))?\}/gu, (all, key, def) => {
    const v = runner.values[key]
    if (v != null && String(v).trim() !== '') return String(v)
    return def != null ? def : all
  })
}

async function run() {
  const w = runner.workflow
  if (!w) return
  for (const p of w.params || []) {
    if (!String(runner.values[p] || '').trim() && !defaultOf(p).trim()) {
      say(`请填写参数「${p}」`, 'error')
      return
    }
  }
  runner.busy = true
  try {
    const res = await api.post(`/workflows/${w.id}/run`, { params: { ...runner.values } })
    runner.open = false
    router.push({ path: '/chat', query: { sid: res.session_id } })
  } catch (e) {
    say(e.message || String(e), 'error')
  } finally {
    runner.busy = false
  }
}

function toCanvas(w) {
  view.value = 'canvas'
  router.push({ path: '/workflows', query: { view: 'canvas', wf: w.id } })
}

async function remove(w) {
  const ok = await confirmDialog({
    title: '删除工作流',
    message: `确定删除工作流「${w.name}」？删除后无法恢复。`,
    confirmText: '删除',
    danger: true
  })
  if (!ok) return
  try {
    await api.del(`/workflows/${w.id}`)
    say('已删除', 'success')
    await load()
  } catch (e) {
    say(e.message || String(e), 'error')
  }
}

onMounted(() => {
  load()
  loadTools()
})

watch(() => route.query.view, (v) => {
  view.value = v === 'canvas' ? 'canvas' : 'list'
})

watch(uiNavigate, (req) => {
  if (req && req.anchor === 'canvas' && view.value !== 'canvas') switchView('canvas')
})

watch(uiRefresh, () => {
  load()
  loadTools()
})
</script>
