<template>
  <div v-if="open" class="modal-mask onboarding-mask" @click.self="skip">
    <div class="modal-card onboarding-card">
      <div class="onboard-head">
        <div class="brand-mark onboard-mark"><BrandMark /></div>
        <div>
          <div class="onboard-kicker">快速开始 · {{ step }}/3</div>
          <h3>{{ step === 1 ? '选一个 AI 模型' : step === 2 ? '填入 API Key' : '测试并启动' }}</h3>
        </div>
        <button class="icon-btn always" title="稍后再说" @click="skip"><AppIcon name="close" :stroke-width="2" /></button>
      </div>

      <div class="onboard-steps">
        <i :class="{ done: step > 1, active: step === 1 }"></i>
        <i :class="{ done: step > 2, active: step === 2 }"></i>
        <i :class="{ active: step === 3 }"></i>
      </div>

      <!-- Step 1 -->
      <div v-if="step === 1" class="onboard-body">
        <p class="modal-sub">选一个你已经有账号的服务商，其他地址与模型名会自动填好，不用自己背接口地址。</p>
        <div class="onboard-presets">
          <button
            v-for="p in chatPresets"
            :key="p.label"
            class="preset-chip"
            :class="{ active: form.name === p.label }"
            @click="pick(p)"
          >{{ p.label }}</button>
        </div>
        <div class="onboard-fields">
          <div class="modal-field"><label>名称</label><input v-model="form.name" /></div>
          <div class="modal-field"><label>模型名</label><input v-model="form.model" /></div>
          <div class="modal-field span-2"><label>Base URL</label><input v-model="form.base_url" /></div>
        </div>
      </div>

      <!-- Step 2 -->
      <div v-else-if="step === 2" class="onboard-body">
        <p class="modal-sub">
          已经选好 <b>{{ form.name }}</b>（{{ form.model }}）。把你在服务商控制台创建的 API Key 粘进来即可，
          Key 会加密保存在本机，不会上传到任何第三方服务器。
        </p>
        <div class="modal-field">
          <label>API Key</label>
          <input v-model="form.api_key" type="password" autocomplete="off" placeholder="sk-..." @keydown.enter="next" />
        </div>
        <div class="onboard-tip">还没有 Key？去对应服务商控制台创建后回来粘贴；这一步没法代劳，但后面所有配置都可以让小助手帮你完成。</div>
      </div>

      <!-- Step 3 -->
      <div v-else class="onboard-body">
        <div v-if="testing" class="onboard-state">
          <span class="mini-dots"><i></i><i></i><i></i></span> 正在连接 {{ form.name }}…
        </div>
        <div v-else-if="result && result.ok" class="onboard-state ok">
          连接成功！模型回复：{{ result.note || 'pong' }}
        </div>
        <div v-else-if="result" class="onboard-state bad">
          连接失败：{{ result.error }}<br />
          <span class="onboard-tip">请检查 Key 是否正确、账户是否有余额，或换一个供应商。</span>
        </div>
        <div v-else class="onboard-state">点下方「测试并保存」验证连通性。</div>
        <div v-if="result && result.ok" class="onboard-next">
          接下来可以点右下角金色小圆球，直接对助手说「让文档问答更准」或「帮我接个文件系统 MCP」。
        </div>
      </div>

      <div class="onboard-foot">
        <button class="btn sm" @click="skip">稍后再说</button>
        <div class="onboard-foot-right">
          <button v-if="step > 1" class="btn sm" :disabled="testing" @click="step--">上一步</button>
          <button v-if="step < 3" class="btn primary sm" :disabled="!canNext" @click="next">下一步</button>
          <button v-else class="btn primary sm" :disabled="testing" @click="finish">
            {{ testing ? '测试中…' : (result && result.ok ? '开始使用' : '测试并保存') }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref, reactive, computed, watch } from 'vue'
import { api } from '../api/client'
import AppIcon from './AppIcon.vue'
import BrandMark from './BrandMark.vue'
import { onboardingOpen } from '../utils/setupBus'

const open = onboardingOpen
const step = ref(1)
const chatPresets = ref([])
const testing = ref(false)
const result = ref(null)
const form = reactive({ name: 'DeepSeek', base_url: 'https://api.deepseek.com/v1', model: 'deepseek-v4-flash', api_key: '' })

const canNext = computed(() => !!(form.name.trim() && form.model.trim() && form.base_url.trim() && (step.value === 1 || form.api_key.trim())))

function pick(p) {
  form.name = p.label
  form.base_url = p.base_url
  form.model = p.model
}

function skip() {
  try { localStorage.setItem('agent-onboarding-skipped', '1') } catch (e) { /* ignore */ }
  open.value = false
}

function next() {
  if (!canNext.value) return
  result.value = null
  step.value++
}

async function finish() {
  if (result.value && result.value.ok) {
    open.value = false
    return
  }
  testing.value = true
  result.value = null
  try {
    result.value = await api.post('/setup/quick-model', {
      name: form.name.trim(),
      kind: 'chat',
      base_url: form.base_url.trim(),
      model: form.model.trim(),
      api_key: form.api_key.trim(),
      test: true,
      is_default: true
    })
  } catch (e) {
    result.value = { ok: false, error: e.message || String(e) }
  } finally {
    testing.value = false
  }
}

watch(open, async (v) => {
  if (!v) return
  step.value = 1
  result.value = null
  try {
    const presets = await api.get('/setup/model-presets')
    chatPresets.value = presets.chat || []
    if (chatPresets.value.length) pick(chatPresets.value[0])
  } catch (e) {
    chatPresets.value = []
  }
})
</script>
