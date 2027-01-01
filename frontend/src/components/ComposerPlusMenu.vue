<!--
  输入框左侧「+」：主动选择文件、截图、技能、工具与对话快捷控制。
  选中项以标签形式贴在输入框上方，由 ChatView 负责管理状态与固定（pin）持久化。
-->
<template>
  <div ref="wrapEl" class="pick-wrap">
    <button
      class="pick-trigger"
      :class="{ active: open }"
      :disabled="disabled"
      type="button"
      title="添加文件、截屏、技能、工具与快捷控制"
      aria-label="打开功能面板"
      @click="toggle"
    >
      <AppIcon name="plus" :stroke-width="2" />
    </button>

    <transition name="pickPop">
      <div v-if="open" class="pick-panel" role="dialog" aria-label="功能面板">
        <div class="pick-search">
          <AppIcon name="search" :stroke-width="1.8" />
          <input
            ref="searchEl"
            v-model="query"
            type="text"
            placeholder="搜索技能、工具或功能…"
            autocomplete="off"
            @keydown.esc.stop="close"
          />
          <button v-if="query" class="pick-clear" type="button" title="清空搜索" @click="query = ''">
            <AppIcon name="close" :stroke-width="2" />
          </button>
        </div>

        <div class="pick-scroll">
          <!-- 文件与截图 -->
          <template v-if="showFiles">
            <div class="pick-sec">文件与截图</div>
            <button class="pick-row" type="button" @click="emit('file')">
              <span class="pick-ico"><AppIcon name="file" :stroke-width="1.8" /></span>
              <span class="pick-main">
                <span class="pick-title">上传文件</span>
                <span class="pick-sub">选择本地文件，也可以直接拖进输入框</span>
              </span>
            </button>
            <button class="pick-row" type="button" @click="emit('screenshot')">
              <span class="pick-ico"><AppIcon name="camera" :stroke-width="1.8" /></span>
              <span class="pick-main">
                <span class="pick-title">截屏</span>
                <span class="pick-sub">截取屏幕或窗口，作为图片附件发给模型看</span>
              </span>
            </button>
          </template>

          <!-- 对话控制 -->
          <template v-if="showControls">
            <div class="pick-sec">对话控制</div>
            <button
              v-for="q in filteredQuick"
              :key="q.id"
              class="pick-row"
              :class="{ on: isPicked('quick', q.id) }"
              type="button"
              @click="emit('pick', { kind: 'quick', id: q.id, label: q.label, sub: q.sub })"
            >
              <span class="pick-ico"><AppIcon :name="q.icon" :stroke-width="1.8" /></span>
              <span class="pick-main">
                <span class="pick-title">{{ q.label }}</span>
                <span class="pick-sub">{{ q.sub }}</span>
              </span>
              <AppIcon v-if="isPicked('quick', q.id)" name="check" class="pick-check" :stroke-width="2" />
            </button>
            <button v-if="matchOne(ctrlKw.saver)" class="pick-row" type="button" @click="toggleSaver">
              <span class="pick-ico"><AppIcon name="brain" :stroke-width="1.8" /></span>
              <span class="pick-main">
                <span class="pick-title">省 token 模式</span>
                <span class="pick-sub">更激进地压缩历史上下文、限制单次工具返回长度</span>
              </span>
              <span class="pick-state" :class="{ on: gov.saver_mode }">{{ gov.saver_mode ? '已开启' : '已关闭' }}</span>
            </button>
            <button v-if="matchOne(ctrlKw.model)" class="pick-row" type="button" @click="modelOpen = !modelOpen">
              <span class="pick-ico"><AppIcon name="chat" :stroke-width="1.8" /></span>
              <span class="pick-main">
                <span class="pick-title">切换模型</span>
                <span class="pick-sub">当前：{{ currentModelName }}</span>
              </span>
              <AppIcon name="chevron" class="pick-arrow" :class="{ open: modelOpen }" :stroke-width="2" />
            </button>
            <div v-if="modelOpen && matchOne(ctrlKw.model)" class="pick-sublist">
              <button
                v-for="m in chatModels"
                :key="m.id"
                class="pick-row sub"
                :class="{ on: m.is_default }"
                type="button"
                :disabled="switching"
                @click="switchModel(m)"
              >
                <span class="pick-main">
                  <span class="pick-title">{{ m.name }}</span>
                  <span class="pick-sub">{{ m.model }}</span>
                </span>
                <AppIcon v-if="m.is_default" name="check" class="pick-check" :stroke-width="2" />
              </button>
              <div v-if="!chatModels.length" class="pick-empty">还没有配置对话模型，可到「设置」添加</div>
            </div>
          </template>

          <!-- 技能 -->
          <template v-if="filteredSkills.length">
            <div class="pick-sec">技能 <span class="pick-sec-note">点选后按它的做法执行本轮</span></div>
            <button
              v-for="s in filteredSkills"
              :key="s.slug"
              class="pick-row"
              :class="{ on: isPicked('skill', s.slug) }"
              type="button"
              :title="s.use + (s.when ? '；适用：' + s.when : '')"
              @click="emit('pick', { kind: 'skill', id: s.slug, label: s.name, sub: s.use })"
            >
              <span class="pick-ico"><AppIcon :name="s.kind === 'code' ? 'code' : 'brain'" :stroke-width="1.8" /></span>
              <span class="pick-main">
                <span class="pick-title">{{ s.name }} <span v-if="s.kind === 'code'" class="pick-tag">代码</span></span>
                <span class="pick-sub">{{ s.use }}</span>
              </span>
              <AppIcon v-if="isPicked('skill', s.slug)" name="check" class="pick-check" :stroke-width="2" />
            </button>
          </template>

          <!-- 工具 -->
          <template v-if="filteredTools.length">
            <div class="pick-sec">工具 <span class="pick-sec-note">本轮优先使用；未开启的会临时启用</span></div>
            <button
              v-for="t in filteredTools"
              :key="t.name"
              class="pick-row"
              :class="{ on: isPicked('tool', t.name), blocked: t.available === false }"
              type="button"
              :disabled="t.available === false"
              :title="t.available === false ? ('当前被禁用：' + (t.blocked_reason || '未开启全局开关')) : t.description"
              @click="emit('pick', { kind: 'tool', id: t.name, label: t.display_name || t.name, sub: t.description })"
            >
              <span class="pick-ico"><AppIcon :name="toolCategoryIcon(t.category)" :stroke-width="1.8" /></span>
              <span class="pick-main">
                <span class="pick-title">
                  {{ t.display_name || t.name }}
                  <span v-if="t.available === false" class="pick-tag warn">被禁用</span>
                  <span v-else-if="!t.enabled" class="pick-tag">未开启</span>
                </span>
                <span class="pick-sub">{{ t.name }} · {{ shortDesc(t.description) }}</span>
              </span>
              <AppIcon v-if="isPicked('tool', t.name)" name="check" class="pick-check" :stroke-width="2" />
            </button>
          </template>

          <div v-if="loading" class="pick-empty">正在加载技能与工具…</div>
          <div v-else-if="!hasAny" class="pick-empty">没有匹配「{{ query }}」的技能、工具或功能</div>
        </div>

        <div class="pick-foot">选中项会贴在输入框上方随消息生效；点标签上的图钉可固定为每轮自动带上</div>
      </div>
    </transition>
  </div>
</template>

<script setup>
import { ref, reactive, computed, nextTick, onMounted, onBeforeUnmount } from 'vue'
import { api } from '../api/client'
import { skillHint } from '../utils/skillHints'
import AppIcon from './AppIcon.vue'

const props = defineProps({
  picked: { type: Array, default: () => [] },
  disabled: { type: Boolean, default: false }
})
const emit = defineEmits(['pick', 'file', 'screenshot', 'notify'])

const open = ref(false)
const query = ref('')
const loading = ref(false)
const wrapEl = ref(null)
const searchEl = ref(null)

const skills = ref([])
const tools = ref([])
const models = ref([])
const gov = reactive({ saver_mode: false })
const modelOpen = ref(false)
const switching = ref(false)

const QUICK = [
  { id: 'kb', label: '先查本地知识库', sub: '回答优先引用知识库原文并用 [编号] 标注出处', icon: 'knowledge' },
  { id: 'web', label: '先联网搜索', sub: '先联网核实再回答，并附上来源链接', icon: 'search' }
]
const CTRL_KW = {
  kb: '知识库 本地 文档 检索 kb',
  web: '联网 搜索 网页 web',
  saver: 'token 省 精简 saver',
  model: '模型 切换 model'
}

const CATEGORY_LABEL = {
  files: '文件', dev: '开发', search: '搜索', net: '网络', desktop: '桌面',
  mcp: 'MCP', compute: '计算', agent: 'Agent', skill: '技能', security: '安全', other: '其它', setup: '应用设置'
}

function toolCategoryIcon(cat) {
  return ({
    files: 'folder', dev: 'terminal', search: 'search', net: 'http', desktop: 'desktop',
    mcp: 'tools', compute: 'calc', agent: 'plan', skill: 'brain', security: 'shield', setup: 'settings'
  })[cat] || 'tools'
}

function shortDesc(text) {
  const s = String(text || '').replace(/\s+/g, ' ').trim()
  return s.length > 46 ? s.slice(0, 46) + '…' : s
}

const tokens = computed(() => query.value.trim().toLowerCase().split(/\s+/).filter(Boolean))
function matchText(hay) {
  const t = tokens.value
  if (!t.length) return true
  const low = String(hay || '').toLowerCase()
  return t.every((x) => low.includes(x))
}

const skillList = computed(() => skills.value
  .filter((s) => s.enabled !== false)
  .map((s) => {
    const hint = skillHint(s.slug) || {}
    return {
      slug: s.slug,
      name: s.name,
      kind: s.kind,
      use: hint.use || s.description || s.name,
      when: hint.when || ''
    }
  })
  .sort((a, b) => (a.kind === b.kind ? a.name.localeCompare(b.name, 'zh') : (a.kind === 'code' ? -1 : 1))))

const toolList = computed(() => tools.value
  .map((t) => ({
    name: t.name,
    display_name: t.display_name || t.name,
    description: t.description || '',
    category: t.category || 'other',
    categoryLabel: CATEGORY_LABEL[t.category] || t.category || '其它',
    enabled: !!t.enabled,
    available: t.available !== false,
    blocked_reason: t.blocked_reason || ''
  }))
  .sort((a, b) => (a.category === b.category ? a.display_name.localeCompare(b.display_name, 'zh') : a.category.localeCompare(b.category))))

const filteredSkills = computed(() => skillList.value.filter((s) => matchText(`${s.name} ${s.slug} ${s.use} ${s.when}`)))
const filteredTools = computed(() => toolList.value.filter((t) => matchText(`${t.name} ${t.display_name} ${t.description} ${t.categoryLabel}`)))
const filteredQuick = computed(() => QUICK.filter((q) => matchText(`${q.label} ${q.sub} ${q.id} ${CTRL_KW[q.id] || ''}`)))

const ctrlKw = {
  saver: CTRL_KW.saver,
  model: CTRL_KW.model
}
function matchOne(kw) {
  return matchText(kw)
}

const showFiles = computed(() => matchText('上传文件 添加附件 文件 截图 截屏 屏幕 窗口 相机 图片 file screenshot'))
const showControls = computed(() => filteredQuick.value.length > 0 || matchOne(ctrlKw.saver) || matchOne(ctrlKw.model))
const hasAny = computed(() => showFiles.value || showControls.value || filteredSkills.value.length > 0 || filteredTools.value.length > 0)

const chatModels = computed(() => models.value.filter((m) => m.kind === 'chat'))
const currentModelName = computed(() => {
  const m = chatModels.value.find((x) => x.is_default) || chatModels.value[0]
  return m ? (m.name || m.model) : '未配置'
})

function isPicked(kind, id) {
  return props.picked.some((p) => p.kind === kind && p.id === id)
}

async function loadAll() {
  loading.value = true
  const [sk, tl, gv, md] = await Promise.allSettled([
    api.get('/skills'),
    api.get('/tools'),
    api.get('/governance/config'),
    api.get('/model-configs')
  ])
  if (sk.status === 'fulfilled' && Array.isArray(sk.value)) skills.value = sk.value
  if (tl.status === 'fulfilled' && Array.isArray(tl.value)) tools.value = tl.value
  if (gv.status === 'fulfilled' && gv.value && gv.value.config) gov.saver_mode = !!gv.value.config.saver_mode
  if (md.status === 'fulfilled' && Array.isArray(md.value)) models.value = md.value
  loading.value = false
}

function toggle() {
  if (props.disabled) return
  open.value = !open.value
  if (open.value) {
    modelOpen.value = false
    loadAll()
    nextTick(() => {
      if (searchEl.value) searchEl.value.focus()
    })
  }
}
function close() {
  open.value = false
  modelOpen.value = false
}

async function toggleSaver() {
  const next = !gov.saver_mode
  try {
    await api.put('/governance/config', { saver_mode: next })
    gov.saver_mode = next
    emit('notify', next ? '已开启省 token 模式（全局生效）' : '已关闭省 token 模式')
  } catch (e) {
    emit('notify', '设置失败：' + (e.message || e))
  }
}

async function switchModel(m) {
  if (switching.value) return
  if (m.is_default) {
    modelOpen.value = false
    return
  }
  switching.value = true
  try {
    await api.put(`/model-configs/${m.id}`, { is_default: true })
    models.value = models.value.map((x) => (x.kind === 'chat' ? { ...x, is_default: x.id === m.id } : x))
    modelOpen.value = false
    emit('notify', `已切换对话模型：${m.name || m.model}`)
  } catch (e) {
    emit('notify', '切换失败：' + (e.message || e))
  } finally {
    switching.value = false
  }
}

function onDocDown(e) {
  if (!open.value) return
  if (wrapEl.value && !wrapEl.value.contains(e.target)) close()
}
onMounted(() => {
  document.addEventListener('mousedown', onDocDown)
})
onBeforeUnmount(() => {
  document.removeEventListener('mousedown', onDocDown)
})
</script>
