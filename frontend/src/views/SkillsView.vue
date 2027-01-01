<template>
  <div class="page">
    <header class="page-head">
      <h2>技能库</h2>
      <p class="page-sub">
        技能是可复用的能力单元：<b>提示词技能</b> 是带 {参数} 的步骤做法，工作流步骤引用后运行时会把做法拼进提示；
        <b>可执行技能</b> 是一个 Python 函数（<code>def run(args)</code>），保存后自动注册成工具
        <code>skill_&lt;slug&gt;</code>，Agent 在对话和工作流里都能直接调用。在对话里点「存为工作流」，
        构建器会按需复用已有技能或起草新技能。
      </p>
      <p class="page-sub skill-call-note">
        调用方式：<b>提示词技能不会按聊天内容自动触发</b>，需在工作流步骤里引用，或由「AI 构建工作流」按场景选用；
        可执行技能注册为工具后可由 Agent 自动调用。下方每条标注了「用途」与「何时调用」。
      </p>
    </header>

    <div v-if="notice.text" class="notice" :class="notice.type">{{ notice.text }}</div>

    <div class="card" data-anchor="skills">
      <div class="browser-head">
        <h3>全部技能（{{ skills.length }}）</h3>
        <div class="browser-tools">
          <input
            v-if="skills.length"
            v-model="skillQuery"
            class="skill-search"
            placeholder="搜索技能名 / 说明"
            aria-label="搜索技能"
          />
          <button class="btn sm" @click="load">刷新</button>
          <button class="btn primary sm" @click="openCreate">新建技能</button>
        </div>
      </div>
      <div v-if="loading" class="empty-tip">加载中…</div>
      <div v-else-if="skills.length === 0" class="empty-tip">
        还没有技能。可以手动新建，或在对话里用「存为工作流 → AI 构建工作流」，让构建器按需起草技能。
      </div>
      <div v-else-if="filteredSkills.length === 0" class="empty-tip">没有匹配「{{ skillQuery }}」的技能。</div>
      <div v-for="s in filteredSkills" :key="s.id" class="skill-row">
        <div class="skill-main">
          <div class="config-name">
            <span class="doc-ico"><AppIcon name="brain" /></span>{{ s.name }}
            <span class="tag" :class="s.kind === 'code' ? 'skill-tag-code' : 'skill-tag-prompt'">{{ s.kind === 'code' ? '可执行' : '提示词' }}</span>
            <span v-if="!s.enabled" class="tag">已停用</span>
          </div>
          <div v-if="skillHint(s.slug)" class="skill-hints">
            <div class="skill-hint"><span class="skill-hint-label">用途</span>{{ skillHint(s.slug).use }}</div>
            <div class="skill-hint"><span class="skill-hint-label when">何时调用</span>{{ skillHint(s.slug).when }}</div>
          </div>
          <div v-else class="config-meta">{{ s.description || '（无说明）' }}</div>
          <div v-if="s.param_specs && s.param_specs.length" class="wf-chips">
            <span v-for="p in s.param_specs" :key="p.name" class="tag">&#123;{{ p.name }}&#125;{{ p.default ? '=' + p.default : '' }}</span>
          </div>
          <details v-if="s.kind === 'prompt' && s.prompt" class="skill-detail">
            <summary>查看做法详情</summary>
            <div class="skill-detail-meta">标识 <span class="mono">{{ s.slug }}</span> · 做法原文为英文，供 Agent 执行时参考</div>
            <div class="skill-prompt">{{ s.prompt }}</div>
          </details>
        </div>
        <div class="skill-actions">
          <button v-if="s.kind === 'code'" class="btn sm" @click="toggleTry(s)">{{ tryOpen === s.id ? '收起试跑' : '试运行' }}</button>
          <button class="btn sm" @click="openEdit(s)">编辑</button>
          <button class="btn sm danger" @click="remove(s)">删除</button>
        </div>
        <div v-if="tryOpen === s.id" class="skill-try">
          <textarea v-model="tryArgs" rows="2" class="mono" spellcheck="false" placeholder='参数 JSON，例如 {"n": "5"}'></textarea>
          <div class="skill-try-foot">
            <button class="btn primary sm" :disabled="tryBusy" @click="runSkill(s)">{{ tryBusy ? '运行中…' : '运行' }}</button>
            <span class="config-meta">在隔离子进程里跑 run(args)，20 秒超时</span>
          </div>
          <pre v-if="tryResult" class="skill-result" :class="{ bad: tryResult.bad }">{{ tryResult.text }}</pre>
        </div>
      </div>
    </div>

    <!-- 新建 / 编辑技能 -->
    <teleport to="body">
      <div v-if="editor.open" class="modal-mask" @click.self="editor.open = false">
        <div class="modal-card skill-modal">
          <div class="modal-head">
            <h3>{{ editor.id ? '编辑技能' : '新建技能' }}</h3>
            <button class="icon-btn always" @click="editor.open = false"><AppIcon name="close" :stroke-width="2" /></button>
          </div>
          <p class="modal-sub">
            提示词技能适合「做法固定」的步骤；可执行技能适合「计算/解析/格式转换」这类需要确定性结果的步骤。
            保存后会立即生效，无需重启。
          </p>
          <div class="skill-form-grid">
            <label class="modal-field">名称<input v-model="editor.name" maxlength="40" placeholder="例如：按区域汇总分析" /></label>
            <label class="modal-field">类型
              <AppSelect v-model="editor.kind" :options="SKILL_KIND_OPTIONS" />
            </label>
          </div>
          <label class="modal-field">说明<input v-model="editor.description" maxlength="400" placeholder="一句话说明它能做什么" /></label>
          <label v-if="editor.kind === 'code'" class="modal-field">工具标识 slug（可选）
            <input v-model="editor.slug" maxlength="32" placeholder="小写字母/数字/下划线，例如 ratio_calc；留空自动生成" />
          </label>
          <label v-if="editor.kind === 'prompt'" class="modal-field">步骤提示词模板
            <textarea v-model="editor.prompt" rows="5" spellcheck="false" placeholder="按 {区域字段} 对 {数值字段} 分组汇总，输出各组合计与占比。"></textarea>
          </label>
          <label v-else class="modal-field">Python 代码
            <textarea v-model="editor.code" rows="10" class="mono" spellcheck="false" placeholder="def run(args: dict):&#10;    nums = [float(x) for x in str(args.get('values', '')).split(',')]&#10;    total = sum(nums) or 1&#10;    return {'total': total, 'ratios': [round(n / total * 100, 1) for n in nums]}"></textarea>
          </label>
          <div v-if="editor.kind === 'code'" class="modal-sub">
            必须定义 <code>def run(args: dict)</code> 并 return 结果（字符串或可转为 JSON 的值）；可用标准库与 openpyxl / pandas / python-docx / python-pptx 等；
            禁止 <code>subprocess</code>、<code>os.system</code>、<code>os.remove</code>、<code>shutil.rmtree</code>、<code>socket</code>、<code>ctypes</code> 等写法。
          </div>
          <label class="modal-field">参数（每行一个：名称 | 说明 | 默认值）
            <textarea v-model="editor.paramsText" rows="3" spellcheck="false" placeholder="区域字段 | 分组列 | 区域&#10;数值字段 | 汇总列 | 销售额"></textarea>
          </label>
          <label class="modal-field">推荐工具（逗号分隔，可选）
            <input v-model="editor.toolsText" placeholder="例如：python_exec, create_artifact" />
          </label>
          <label class="check sm skill-enabled"><input v-model="editor.enabled" type="checkbox" /> 启用（可执行技能会注册为 Agent 工具）</label>
          <div v-if="editor.error" class="notice error">{{ editor.error }}</div>
          <div class="modal-foot">
            <button class="btn" @click="editor.open = false">取消</button>
            <button class="btn primary" :disabled="editor.saving" @click="save">{{ editor.saving ? '保存中…' : '保存技能' }}</button>
          </div>
        </div>
      </div>
    </teleport>
  </div>
</template>

<script setup>
import { ref, reactive, computed, onMounted, watch } from 'vue'
import { api } from '../api/client'
import AppIcon from '../components/AppIcon.vue'
import AppSelect from '../components/AppSelect.vue'
import { confirmDialog } from '../utils/confirm'
import { uiRefresh } from '../utils/setupBus'
import { skillHint } from '../utils/skillHints'

const SKILL_KIND_OPTIONS = [
  { value: 'prompt', label: '提示词技能（步骤做法模板）' },
  { value: 'code', label: '可执行技能（Python → 工具）' }
]

const skills = ref([])
const skillQuery = ref('')
const filteredSkills = computed(() => {
  const q = skillQuery.value.trim().toLowerCase()
  if (!q) return skills.value
  return skills.value.filter((s) => {
    const h = skillHint(s.slug)
    return [s.name, s.slug, s.description, s.prompt, h && h.use, h && h.when]
      .some((v) => String(v || '').toLowerCase().includes(q))
  })
})
const loading = ref(true)
const notice = reactive({ text: '', type: 'info' })
let noticeTimer = null

function say(text, type = 'info') {
  notice.text = text
  notice.type = type
  if (noticeTimer) clearTimeout(noticeTimer)
  if (text) {
    noticeTimer = setTimeout(() => {
      if (notice.text === text) notice.text = ''
    }, 5000)
  }
}

const editor = reactive({
  open: false,
  id: '',
  name: '',
  slug: '',
  description: '',
  kind: 'prompt',
  prompt: '',
  code: '',
  paramsText: '',
  toolsText: '',
  enabled: true,
  saving: false,
  error: ''
})

const tryOpen = ref('')
const tryArgs = ref('')
const tryBusy = ref(false)
const tryResult = ref(null)

async function load() {
  loading.value = true
  try {
    skills.value = await api.get('/skills')
  } catch (e) {
    say(e.message || String(e), 'error')
  } finally {
    loading.value = false
  }
}

function paramsToText(specs) {
  return (specs || []).map((p) => [p.name, p.desc || '', p.default || ''].join(' | ')).join('\n')
}

function textToParams(text) {
  const out = []
  for (const line of String(text || '').split('\n')) {
    const raw = line.trim()
    if (!raw) continue
    const parts = raw.split('|').map((s) => s.trim())
    const rawName = parts[0] || ''
    const eq = rawName.includes('=') ? rawName.split('=') : []
    const name = (eq[0] || rawName).replace(/[{}]/g, '').trim()
    if (!name) continue
    out.push({ name, desc: parts[1] || '', default: parts[2] || (eq[1] || '').trim() })
  }
  return out
}

function openCreate() {
  Object.assign(editor, {
    open: true, id: '', name: '', slug: '', description: '', kind: 'prompt',
    prompt: '', code: '', paramsText: '', toolsText: '', enabled: true, saving: false, error: ''
  })
}

function openEdit(s) {
  Object.assign(editor, {
    open: true,
    id: s.id,
    name: s.name,
    slug: s.slug || '',
    description: s.description || '',
    kind: s.kind || 'prompt',
    prompt: s.prompt || '',
    code: s.code || '',
    paramsText: paramsToText(s.param_specs),
    toolsText: (s.tools || []).join(', '),
    enabled: !!s.enabled,
    saving: false,
    error: ''
  })
}

async function save() {
  if (!editor.name.trim()) {
    editor.error = '请填写技能名称'
    return
  }
  const payload = {
    name: editor.name.trim(),
    slug: editor.kind === 'code' ? editor.slug.trim() : '',
    description: editor.description.trim(),
    kind: editor.kind,
    prompt: editor.kind === 'prompt' ? editor.prompt : '',
    code: editor.kind === 'code' ? editor.code : '',
    params: textToParams(editor.paramsText),
    tools: editor.toolsText.split(/[,，]/).map((s) => s.trim()).filter(Boolean),
    enabled: !!editor.enabled
  }
  editor.saving = true
  editor.error = ''
  try {
    if (editor.id) await api.put(`/skills/${editor.id}`, payload)
    else await api.post('/skills', payload)
    editor.open = false
    say(editor.id ? '技能已更新' : '技能已保存', 'success')
    await load()
  } catch (e) {
    editor.error = e.message || String(e)
  } finally {
    editor.saving = false
  }
}

async function remove(s) {
  const ok = await confirmDialog({
    title: '删除技能',
    message: `确定删除技能「${s.name}」？\n${s.kind === 'code' ? `工具 ${s.tool} 会一并下线；` : ''}引用它的工作流步骤里会保留文字提示，但不再带这个技能的做法。`,
    confirmText: '删除',
    danger: true
  })
  if (!ok) return
  try {
    await api.del(`/skills/${s.id}`)
    say('已删除', 'success')
    if (tryOpen.value === s.id) tryOpen.value = ''
    await load()
  } catch (e) {
    say(e.message || String(e), 'error')
  }
}

function toggleTry(s) {
  tryResult.value = null
  if (tryOpen.value === s.id) {
    tryOpen.value = ''
    return
  }
  tryOpen.value = s.id
  const demo = {}
  for (const p of s.param_specs || []) demo[p.name] = p.default || ''
  tryArgs.value = JSON.stringify(demo)
}

async function runSkill(s) {
  let args = {}
  try {
    args = JSON.parse(tryArgs.value || '{}')
  } catch (e) {
    tryResult.value = { bad: true, text: '参数不是合法 JSON：' + (e.message || e) }
    return
  }
  tryBusy.value = true
  tryResult.value = null
  try {
    const res = await api.post(`/skills/${s.id}/run`, { args })
    const text = res.ok
      ? JSON.stringify(res.result, null, 2)
      : `${res.error || '执行失败'}${res.traceback ? '\n' + res.traceback : ''}`
    tryResult.value = { bad: !res.ok, text: `${text}\n（${res.duration_ms || 0}ms）` }
  } catch (e) {
    tryResult.value = { bad: true, text: e.message || String(e) }
  } finally {
    tryBusy.value = false
  }
}

onMounted(load)
watch(uiRefresh, () => load())
</script>
