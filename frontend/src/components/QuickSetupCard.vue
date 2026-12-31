<template>
  <div class="card quick-setup-card">
    <div class="browser-head">
      <div>
        <h3>一句话场景配置</h3>
        <div class="config-meta">不用自己拼命令、找开关：选一个目的，剩下的自动配好，改配置前会先给你确认。</div>
      </div>
      <button class="btn sm" :disabled="busy" @click="load">刷新状态</button>
    </div>

    <div class="scenario-grid">
      <div v-for="s in scenarios" :key="s.key" class="scenario-item" :class="{ ready: s.ready }">
        <div class="scenario-top">
          <span class="scenario-ico"><AppIcon :name="s.icon || 'tools'" :stroke-width="1.8" /></span>
          <span class="tag" :class="s.ready ? 'ok-tag' : ''">{{ s.ready ? '已就绪' : '待配置' }}</span>
        </div>
        <div class="scenario-title">{{ s.title }}</div>
        <div class="scenario-desc">{{ s.desc }}</div>
        <div class="scenario-hint">{{ s.hint }}</div>
        <button class="btn sm" :class="s.ready ? '' : 'primary'" :disabled="busy" @click="apply(s)">
          {{ busyKey === s.key ? '配置中…' : (s.ready ? '重新检查' : '一键配置') }}
        </button>
      </div>
    </div>

    <div v-if="notice.text" class="notice" :class="notice.type">
      <div>{{ notice.text }}</div>
      <ul v-if="notice.actions && notice.actions.length" class="quick-actions">
        <li v-for="(a, i) in notice.actions" :key="i">{{ a }}</li>
      </ul>
      <ul v-if="notice.warnings && notice.warnings.length" class="quick-warnings">
        <li v-for="(w, i) in notice.warnings" :key="i">{{ w }}</li>
      </ul>
    </div>

    <!-- 需要补少量信息时内联处理，不跳页 -->
    <div v-if="need" class="quick-need">
      <div v-if="need.type === 'embedding_model' || need.type === 'vision_model'" class="modal-field">
        <label>选一个{{ need.type === 'embedding_model' ? '向量' : '视觉' }}模型预设</label>
        <AppSelect v-model="needPreset" :options="presetOptions" />
        <div class="modal-sub">
          若供应商与主模型一致，可直接沿用已填的 Key；否则请到「设置 → 添加模型」填对应 Key 后再回来点一键配置。
        </div>
        <div class="modal-field">
          <label>API Key（同供应商可留空，自动沿用主模型 Key）</label>
          <input v-model="needKey" type="password" autocomplete="off" placeholder="留空则沿用已有主模型 Key" />
        </div>
        <div class="quick-need-foot">
          <button class="btn sm" @click="need = null">取消</button>
          <button class="btn primary sm" :disabled="busy || !needPreset" @click="submitNeed">继续配置</button>
        </div>
      </div>
      <div v-else-if="need.type === 'mcp_args' || need.type === 'mcp_template'" class="modal-field">
        <label>选一个 MCP 模板</label>
        <AppSelect v-model="needTemplate" :options="templateOptions" />
        <div class="modal-field" v-for="field in needFields" :key="field">
          <label>{{ field === 'dir' ? '允许访问的目录（绝对路径）' : '数据库文件路径' }}</label>
          <input v-model="needArgs[field]" :placeholder="field === 'dir' ? '例如 D:/my-project' : '例如 D:/data/app.db'" />
        </div>
        <div class="quick-need-foot">
          <button class="btn sm" @click="need = null">取消</button>
          <button class="btn primary sm" :disabled="busy" @click="submitNeed">连接并启用</button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref, reactive, computed, onMounted } from 'vue'
import { api } from '../api/client'
import AppIcon from '../components/AppIcon.vue'
import AppSelect from '../components/AppSelect.vue'

const scenarios = ref([])
const presets = reactive({ chat: [], embedding: [], vision: [] })
const templates = ref([])
const busy = ref(false)
const busyKey = ref('')
const notice = reactive({ text: '', type: 'info', actions: [], warnings: [] })
const need = ref(null)
const needPreset = ref('')
const needKey = ref('')
const needTemplate = ref('filesystem')
const needArgs = reactive({ dir: '', db: '' })
const activeScenario = ref('')

const presetOptions = computed(() => {
  const list = need.value?.type === 'embedding_model' ? presets.embedding : presets.vision
  return list.filter((p) => p.model).map((p) => ({ value: p.base_url + '||' + p.model, label: `${p.label} · ${p.model}` }))
})
const templateOptions = computed(() => templates.value.map((t) => ({ value: t.key, label: `${t.name} — ${t.desc}` })))
const needFields = computed(() => {
  const t = templates.value.find((x) => x.key === needTemplate.value)
  return t ? t.needs : []
})

async function load() {
  try {
    const [st, p, tpl] = await Promise.all([
      api.get('/setup/status'),
      api.get('/setup/model-presets'),
      api.get('/setup/mcp-templates')
    ])
    scenarios.value = st.scenarios || []
    Object.assign(presets, p)
    templates.value = tpl || []
  } catch (e) {
    notice.text = e.message || String(e)
    notice.type = 'error'
  }
}

function say(text, type = 'info', actions = [], warnings = []) {
  notice.text = text
  notice.type = type
  notice.actions = actions
  notice.warnings = warnings
}

async function apply(s, options = {}) {
  busy.value = true
  busyKey.value = s.key
  activeScenario.value = s.key
  try {
    const res = await api.post(`/setup/scenarios/${s.key}`, { options })
    if (res.needs_input) {
      need.value = res.needs_input
      say(res.warnings.join('；') || '还差一点信息，填好就能继续', 'info', res.actions, res.warnings)
    } else {
      need.value = null
      say(res.ok ? `「${s.title}」已配置完成` : `「${s.title}」部分完成，请看下方提示`, res.ok ? 'success' : 'info', res.actions, res.warnings)
    }
    await load()
  } catch (e) {
    say(e.message || String(e), 'error')
  } finally {
    busy.value = false
    busyKey.value = ''
  }
}

async function submitNeed() {
  const n = need.value
  if (!n) return
  if (n.type === 'embedding_model' || n.type === 'vision_model') {
    const [base_url, model] = String(needPreset.value || '').split('||')
    await apply(scenarios.value.find((s) => s.key === activeScenario.value), { base_url, model, api_key: needKey.value })
    needKey.value = ''
  } else {
    await apply(scenarios.value.find((s) => s.key === 'mcp'), { template: needTemplate.value, ...needArgs })
  }
}

onMounted(load)
</script>
