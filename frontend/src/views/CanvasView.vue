<template>
  <div :class="embedded ? 'canvas-embedded' : 'page canvas-page'">
    <header v-if="!embedded" class="page-head">
      <h2>画布</h2>
      <p class="page-sub">
        节点式编排工作流：拖动节点调整位置，从右侧圆点拖到另一个节点建立先后顺序，保存后按连线顺序作为步骤执行。
      </p>
    </header>

    <div v-if="notice.text" class="notice" :class="notice.type">{{ notice.text }}</div>

    <div class="canvas-bar">
      <AppSelect
        v-model="selectedId"
        :options="workflowOptions"
        mini
        placeholder="— 选择工作流 —"
        @change="loadSelected"
      />
      <button class="btn sm" @click="openCreate"><AppIcon name="plus" :stroke-width="2" />新建</button>
      <span class="canvas-sep"></span>
      <button class="btn sm" :disabled="!selectedId" @click="addNode"><AppIcon name="plus" :stroke-width="2" />步骤节点</button>
      <button class="btn sm" :disabled="!selectedNode && !selectedEdge" @click="deleteSelection"><AppIcon name="trash" :stroke-width="1.9" />删除所选</button>
      <span class="canvas-sep"></span>
      <button class="btn primary sm" :disabled="!selectedId || saving" @click="save">
        <AppIcon name="check" :stroke-width="2" />{{ saving ? '保存中…' : '保存到工作流' }}
      </button>
      <button class="btn sm" :disabled="!selectedId || saving" @click="saveAndGo"><AppIcon name="play" :stroke-width="2" />保存并去运行</button>
      <span class="canvas-hint">双击节点可改标题 · Delete 删除所选</span>
    </div>

    <div v-if="!selectedId" class="card canvas-empty-card">
      <div class="canvas-empty">
        <span class="canvas-empty-ico"><AppIcon name="canvas" :stroke-width="1.6" /></span>
        <div class="canvas-empty-title">还没有打开的工作流</div>
        <div class="canvas-empty-sub">从上方选一个已有工作流，或新建一个开始编排步骤节点。</div>
        <button class="btn primary sm" @click="openCreate"><AppIcon name="plus" :stroke-width="2" />新建工作流</button>
      </div>
    </div>

    <div v-else class="canvas-wrap">
      <div ref="boardEl" class="canvas-board" @pointerdown.self="clearSelection">
        <svg class="canvas-edges" :width="BOARD_W" :height="BOARD_H">
          <defs>
            <marker id="cv-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
              <path d="M 0 0 L 10 5 L 0 10 z" class="cv-arrow-head" />
            </marker>
          </defs>
          <g v-for="(e, i) in edges" :key="`${e.from}-${e.to}`">
            <path :d="edgePath(e)" class="cv-edge-hit" @pointerdown.stop="selectEdge(i)" />
            <path
              :d="edgePath(e)"
              class="cv-edge"
              :class="{ selected: selectedEdge === i }"
              marker-end="url(#cv-arrow)"
            />
          </g>
          <path v-if="linking" :d="tempPath" class="cv-edge temp" />
        </svg>

        <div
          v-for="(n, i) in nodes"
          :key="n.id"
          :data-node-id="n.id"
          class="cv-node"
          :class="{ selected: selectedNode === n.id }"
          :style="{ left: n.x + 'px', top: n.y + 'px' }"
          @pointerdown.stop="selectNode(n.id)"
          @dblclick.stop="renameNode(n)"
        >
          <div class="cv-node-head" @pointerdown.stop.prevent="startDrag($event, n)">
            <span class="cv-node-no">{{ i + 1 }}</span>
            <span class="cv-node-title">{{ n.label || '未命名步骤' }}</span>
          </div>
          <div class="cv-node-body">{{ previewText(n.text) }}</div>
          <span class="cv-port cv-port-in" title="输入"></span>
          <span class="cv-port cv-port-out" title="从这里拖到另一个节点建立连线" @pointerdown.stop.prevent="startLink($event, n)"></span>
        </div>
      </div>

      <ResizeHandle
        side="right"
        :width="sideWidth"
        :min="240"
        :max="560"
        :default-width="300"
        label="属性面板宽度"
        @update:width="setSideWidth"
        @dragend="saveSideWidth"
        @reset="resetSideWidth"
      />

      <aside class="canvas-side" :style="{ width: sideWidth + 'px' }">
        <template v-if="selectedNodeData">
          <div class="canvas-side-title">节点属性</div>
          <div class="modal-field">
            <label>标题</label>
            <input ref="titleInputEl" v-model="selectedNodeData.label" maxlength="60" />
          </div>
          <div class="modal-field">
            <label>步骤内容（发给 Agent 的指令）</label>
            <textarea v-model="selectedNodeData.text" rows="8" placeholder="例如：读取工作区里的 sales.xlsx，按区域汇总"></textarea>
          </div>
          <div v-if="orderedNodes.length" class="canvas-order">
            <div class="canvas-side-title">执行顺序（按连线）</div>
            <ol class="wf-steps">
              <li v-for="n in orderedNodes" :key="n.id">{{ n.label || previewText(n.text) }}</li>
            </ol>
          </div>
          <button class="btn sm danger" @click="deleteSelection">删除这个节点</button>
        </template>
        <template v-else-if="selectedEdge !== null && edges[selectedEdge]">
          <div class="canvas-side-title">连线</div>
          <div class="config-meta">
            {{ labelOf(edges[selectedEdge].from) }} → {{ labelOf(edges[selectedEdge].to) }}
          </div>
          <button class="btn sm danger" @click="deleteSelection">删除这条连线</button>
        </template>
        <template v-else>
          <div class="canvas-side-title">提示</div>
          <div class="config-meta">
            点节点编辑标题和步骤内容；从节点右侧的圆点拖到另一个节点即可连线。
            没有连线的节点按纵向位置顺序排在后面。
          </div>
        </template>
        <div v-if="selectedWf" class="canvas-meta">
          <div class="canvas-side-title">当前工作流</div>
          <div class="config-meta">
            {{ selectedWf.name }}<br />
            <span v-if="selectedWf.params.length">参数：{{ selectedWf.params.map((p) => '{' + p + '}').join(' ') }}</span>
            <span v-else>没有参数</span>
          </div>
        </div>
      </aside>
    </div>

    <!-- 新建 -->
    <div v-if="creator.open" class="modal-mask" @click.self="creator.open = false">
      <div class="modal-card sm">
        <div class="modal-head">
          <h3>新建工作流</h3>
          <button class="icon-btn" @click="creator.open = false"><AppIcon name="close" /></button>
        </div>
        <div class="modal-field">
          <label>名称</label>
          <input v-model="creator.name" placeholder="例如：销售报表生成" @keydown.enter="create" />
        </div>
        <div class="modal-foot">
          <button class="btn" @click="creator.open = false">取消</button>
          <button class="btn primary" :disabled="creator.busy" @click="create">{{ creator.busy ? '创建中…' : '创建' }}</button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref, reactive, computed, onMounted, onBeforeUnmount, watch, nextTick } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api } from '../api/client'
import AppIcon from '../components/AppIcon.vue'
import ResizeHandle from '../components/ResizeHandle.vue'
import AppSelect from '../components/AppSelect.vue'
import { usePanelWidth } from '../utils/layoutPrefs'

defineProps({ embedded: { type: Boolean, default: false } })

const BOARD_W = 1800
const BOARD_H = 1100
const NODE_W = 220
const NODE_H = 96

const route = useRoute()
const router = useRouter()

const workflows = ref([])

// 右侧属性面板宽度可拖动调节，自动记住
const {
  width: sideWidth,
  setWidth: setSideWidth,
  save: saveSideWidth,
  reset: resetSideWidth
} = usePanelWidth('canvas-side', { fallback: 300, min: 240, max: 560 })
const selectedId = ref('')
const workflowOptions = computed(() => workflows.value.map((w) => ({ value: w.id, label: w.name })))
const nodes = ref([])
const edges = ref([])
const selectedNode = ref('')
const selectedEdge = ref(null)
const linking = ref(null)
const cursor = reactive({ x: 0, y: 0 })
const saving = ref(false)
const boardEl = ref(null)
const titleInputEl = ref(null)
const notice = reactive({ text: '', type: 'info' })
const creator = reactive({ open: false, name: '', busy: false })

let drag = null
let seq = 1

const selectedWf = computed(() => workflows.value.find((w) => w.id === selectedId.value) || null)
const selectedNodeData = computed(() => nodes.value.find((n) => n.id === selectedNode.value) || null)

const orderedNodes = computed(() => computeOrder(nodes.value, edges.value))

const tempPath = computed(() => {
  if (!linking.value) return ''
  const from = nodes.value.find((n) => n.id === linking.value.from)
  if (!from) return ''
  return bezier(from.x + NODE_W, from.y + 26, cursor.x, cursor.y)
})

function say(text, type = 'info') {
  notice.text = text
  notice.type = type
  if (text) setTimeout(() => { if (notice.text === text) notice.text = '' }, 4500)
}

function previewText(text) {
  const t = String(text || '').replace(/\s+/g, ' ').trim()
  if (!t) return '（还没有内容，点开填写步骤指令）'
  return t.length > 54 ? t.slice(0, 54) + '…' : t
}

function labelOf(id) {
  const n = nodes.value.find((x) => x.id === id)
  return n ? n.label || previewText(n.text) : id
}

function bezier(x1, y1, x2, y2) {
  const dx = Math.max(40, Math.abs(x2 - x1) * 0.5)
  return `M ${x1} ${y1} C ${x1 + dx} ${y1}, ${x2 - dx} ${y2}, ${x2} ${y2}`
}

function edgePath(e) {
  const a = nodes.value.find((n) => n.id === e.from)
  const b = nodes.value.find((n) => n.id === e.to)
  if (!a || !b) return ''
  // 目标在右侧：从右侧输出口水平连过去；否则（上下堆叠或向左回连）从底部连到顶部
  if (b.x >= a.x + NODE_W + 16) {
    return bezier(a.x + NODE_W, a.y + 26, b.x, b.y + 26)
  }
  const sx = a.x + NODE_W / 2
  const sy = a.y + NODE_H
  const tx = b.x + NODE_W / 2
  const ty = b.y
  const dy = Math.max(26, Math.abs(ty - sy) * 0.5)
  return `M ${sx} ${sy} C ${sx} ${ty < sy ? sy - dy : sy + dy}, ${tx} ${ty < sy ? ty + dy : ty - dy}, ${tx} ${ty}`
}

// 按连线推导执行顺序（从入度为 0 的起点沿链走；分叉/成环则退回按坐标排序）
function computeOrder(ns, es) {
  if (!ns.length) return []
  const byY = [...ns].sort((a, b) => a.y - b.y || a.x - b.x)
  const out = new Map(ns.map((n) => [n.id, []]))
  const indeg = new Map(ns.map((n) => [n.id, 0]))
  for (const e of es) {
    if (!out.has(e.from) || !indeg.has(e.to) || e.from === e.to) continue
    out.get(e.from).push(e.to)
    indeg.set(e.to, indeg.get(e.to) + 1)
  }
  const roots = ns.filter((n) => indeg.get(n.id) === 0).sort((a, b) => a.y - b.y || a.x - b.x)
  const result = []
  const seen = new Set()
  let cur = roots[0] || byY[0]
  while (cur && !seen.has(cur.id)) {
    seen.add(cur.id)
    result.push(cur)
    const nexts = (out.get(cur.id) || [])
      .map((id) => ns.find((n) => n.id === id))
      .filter((n) => n && !seen.has(n.id))
    if (nexts.length !== 1) {
      // 分叉或断开：从剩余的节点里按坐标顺序继续
      const rest = byY.filter((n) => !seen.has(n.id))
      cur = rest[0] || null
    } else {
      cur = nexts[0]
    }
  }
  for (const n of byY) if (!seen.has(n.id)) result.push(n)
  return result
}

function clearSelection() {
  selectedNode.value = ''
  selectedEdge.value = null
}

function selectNode(id) {
  selectedNode.value = id
  selectedEdge.value = null
}

function selectEdge(i) {
  selectedEdge.value = i
  selectedNode.value = ''
}

function renameNode(n) {
  // 不再弹系统原生 prompt：选中节点后把焦点落到右侧属性面板的标题输入框
  selectNode(n.id)
  nextTick(() => {
    const el = titleInputEl.value
    if (el) {
      el.focus()
      el.select()
    }
  })
}

function addNode() {
  const idx = nodes.value.length
  const id = `n${seq++}`
  // 放在现有节点下方偏右一点，避免重叠
  const last = orderedNodes.value[orderedNodes.value.length - 1]
  const x = last ? Math.min(last.x + 30, BOARD_W - NODE_W - 40) : 80
  const y = last ? Math.min(last.y + 140, BOARD_H - 160) : 80
  nodes.value.push({ id, label: `步骤 ${idx + 1}`, text: '', x, y })
  selectNode(id)
}

function deleteSelection() {
  if (selectedEdge.value !== null) {
    edges.value.splice(selectedEdge.value, 1)
    selectedEdge.value = null
    return
  }
  const id = selectedNode.value
  if (!id) return
  nodes.value = nodes.value.filter((n) => n.id !== id)
  edges.value = edges.value.filter((e) => e.from !== id && e.to !== id)
  selectedNode.value = ''
}

function boardPoint(ev) {
  const el = boardEl.value
  const rect = el.getBoundingClientRect()
  return { x: ev.clientX - rect.left + el.scrollLeft, y: ev.clientY - rect.top + el.scrollTop }
}

function startDrag(ev, n) {
  endDrag()
  drag = { id: n.id, sx: ev.clientX, sy: ev.clientY, ox: n.x, oy: n.y }
  window.addEventListener('pointermove', onDragMove, true)
  window.addEventListener('pointerup', endDrag, true)
  window.addEventListener('pointercancel', endDrag, true)
  window.addEventListener('blur', endDrag)
}

function onDragMove(ev) {
  if (!drag) return
  if (typeof ev.buttons === 'number' && ev.buttons === 0) {
    endDrag()
    return
  }
  const n = nodes.value.find((x) => x.id === drag.id)
  if (!n) return
  n.x = Math.max(8, Math.min(BOARD_W - NODE_W - 8, drag.ox + (ev.clientX - drag.sx)))
  n.y = Math.max(8, Math.min(BOARD_H - 120, drag.oy + (ev.clientY - drag.sy)))
}

function endDrag() {
  window.removeEventListener('pointermove', onDragMove, true)
  window.removeEventListener('pointerup', endDrag, true)
  window.removeEventListener('pointercancel', endDrag, true)
  window.removeEventListener('blur', endDrag)
  drag = null
}

function startLink(ev, n) {
  endLink()
  const p = boardPoint(ev)
  linking.value = { from: n.id }
  cursor.x = p.x
  cursor.y = p.y
  window.addEventListener('pointermove', onLinkMove, true)
  window.addEventListener('pointerup', endLink, true)
  window.addEventListener('pointercancel', endLink, true)
  window.addEventListener('blur', endLink)
}

function onLinkMove(ev) {
  if (typeof ev.buttons === 'number' && ev.buttons === 0) {
    endLink(ev)
    return
  }
  const p = boardPoint(ev)
  cursor.x = p.x
  cursor.y = p.y
}

function endLink(ev) {
  window.removeEventListener('pointermove', onLinkMove, true)
  window.removeEventListener('pointerup', endLink, true)
  window.removeEventListener('pointercancel', endLink, true)
  window.removeEventListener('blur', endLink)
  const from = linking.value && linking.value.from
  linking.value = null
  if (!from || !ev || !Number.isFinite(ev.clientX) || !Number.isFinite(ev.clientY)) return
  const el = document.elementFromPoint(ev.clientX, ev.clientY)
  const target = el && el.closest ? el.closest('[data-node-id]') : null
  const to = target ? target.getAttribute('data-node-id') : ''
  if (!to || to === from) return
  addEdge(from, to)
}

function addEdge(from, to) {
  if (edges.value.some((e) => e.from === from && e.to === to)) return
  // 先判断成环（此时旧连线还在图上，判断结果才准确）；被拒绝时不能丢掉原有连线
  if (reaches(to, from)) {
    say('这条连线会让流程成环，已忽略', 'error')
    return
  }
  // 一个节点的输出、一个节点的输入各只保留一条线，保证是清晰的链
  const kept = edges.value.filter((e) => e.from !== from && e.to !== to)
  edges.value = [...kept, { from, to }]
}

function reaches(start, goal) {
  const stack = [start]
  const seen = new Set()
  while (stack.length) {
    const cur = stack.pop()
    if (cur === goal) return true
    if (seen.has(cur)) continue
    seen.add(cur)
    for (const e of edges.value) if (e.from === cur) stack.push(e.to)
  }
  return false
}

function nodesFromSteps(steps, graph) {
  const saved = graph && Array.isArray(graph.nodes) ? graph.nodes : []
  const savedEdges = graph && Array.isArray(graph.edges) ? graph.edges : []
  let out = []
  if (saved.length) {
    out = saved.map((n) => ({
      id: String(n.id || `n${seq++}`),
      label: String(n.label || '步骤'),
      text: String(n.text || ''),
      x: Number(n.x) || 80,
      y: Number(n.y) || 80
    }))
    edges.value = savedEdges
      .filter((e) => out.some((n) => n.id === e.from) && out.some((n) => n.id === e.to))
      .map((e) => ({ from: String(e.from), to: String(e.to) }))
  } else {
    out = (steps || []).map((text, i) => ({
      id: `n${seq++}`,
      label: `步骤 ${i + 1}`,
      text,
      x: 90,
      y: 70 + i * 140
    }))
    edges.value = []
    for (let i = 0; i < out.length - 1; i++) edges.value.push({ from: out[i].id, to: out[i + 1].id })
  }
  if (!out.length) {
    out = [{ id: `n${seq++}`, label: '步骤 1', text: '', x: 90, y: 80 }]
  }
  // 按已用过的最大编号推进（不能只按节点个数，否则重新载入后新增节点会与旧 id 撞车）
  const maxNo = out.reduce((mx, n) => {
    const m = /^n(\d+)$/.exec(n.id)
    return m ? Math.max(mx, Number(m[1])) : mx
  }, 0)
  seq = Math.max(seq, maxNo + 1)
  return out
}

async function loadList() {
  try {
    workflows.value = await api.get('/workflows')
  } catch (e) {
    say(e.message || String(e), 'error')
  }
}

function loadSelected() {
  clearSelection()
  const wf = selectedWf.value
  if (!wf) {
    nodes.value = []
    edges.value = []
    return
  }
  nodes.value = nodesFromSteps(wf.steps || [], wf.graph || {})
}

async function loadFromRoute() {
  const wf = String(route.query.wf || '')
  if (wf) {
    selectedId.value = wf
    loadSelected()
  } else if (!selectedId.value && workflows.value.length) {
    selectedId.value = workflows.value[0].id
    loadSelected()
  }
}

function openCreate() {
  creator.open = true
  creator.name = ''
  creator.busy = false
}

async function create() {
  const name = creator.name.trim()
  if (!name) {
    say('名称不能为空', 'error')
    return
  }
  creator.busy = true
  try {
    const wf = await api.post('/workflows', { name, description: '', params: [], steps: [], tools: [], graph: {} })
    creator.open = false
    await loadList()
    selectedId.value = wf.id
    loadSelected()
    nextTick(addNode)
    say('已创建，添加节点后记得保存', 'success')
  } catch (e) {
    say(e.message || String(e), 'error')
  } finally {
    creator.busy = false
  }
}

function buildSteps() {
  return orderedNodes.value.map((n) => String(n.text || '').trim()).filter(Boolean)
}

async function save() {
  const wf = selectedWf.value
  if (!wf) return false
  const steps = buildSteps()
  if (!steps.length) {
    say('至少给一个节点填写步骤内容', 'error')
    return false
  }
  saving.value = true
  try {
    const body = {
      name: wf.name,
      description: wf.description || '',
      params: wf.params || [],
      steps,
      tools: wf.tools || [],
      graph: {
        nodes: nodes.value.map((n) => ({ id: n.id, label: n.label, text: n.text, x: Math.round(n.x), y: Math.round(n.y) })),
        edges: edges.value
      }
    }
    const updated = await api.put(`/workflows/${wf.id}`, body)
    const idx = workflows.value.findIndex((w) => w.id === wf.id)
    if (idx >= 0) workflows.value[idx] = updated
    say(`已保存（${steps.length} 个步骤）`, 'success')
    return true
  } catch (e) {
    say(e.message || String(e), 'error')
    return false
  } finally {
    saving.value = false
  }
}

async function saveAndGo() {
  const ok = await save()
  if (ok) router.push({ path: '/workflows' })
}

function onKeydown(ev) {
  if (ev.key !== 'Delete' && ev.key !== 'Backspace') return
  const tag = (ev.target && ev.target.tagName) || ''
  if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return
  if (selectedNode.value || selectedEdge.value !== null) {
    ev.preventDefault()
    deleteSelection()
  }
}

watch(() => route.query.wf, () => loadFromRoute())

onMounted(async () => {
  await loadList()
  loadFromRoute()
  window.addEventListener('keydown', onKeydown)
})

onBeforeUnmount(() => {
  window.removeEventListener('keydown', onKeydown)
  endDrag()
  endLink()
})
</script>
