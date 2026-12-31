<template>
  <div class="assistant-dock" :class="{ open: assistantOpen }">
    <button
      class="assistant-fab"
      :class="{ busy: streaming }"
      :title="assistantOpen ? '收起应用助手' : '打开应用助手 · 带路、改设置、搭技能/工作流/知识库'"
      @click="toggle"
    >
      <BrandMark v-if="!streaming" />
      <span v-else class="mini-dots light"><i></i><i></i><i></i></span>
      <span v-if="!assistantOpen && !streaming && status && !status.onboarding_done" class="fab-dot"></span>
    </button>

    <div v-if="assistantOpen" class="assistant-panel">
      <div class="assistant-head">
        <div class="assistant-title">
          <span class="assistant-ico"><BrandMark /></span>
          <div>
            <div class="assistant-name">应用助手</div>
            <div class="assistant-sub">{{ statusText }}</div>
          </div>
        </div>
        <button class="icon-btn" title="收起" @click="assistantOpen = false"><AppIcon name="close" :stroke-width="2" /></button>
      </div>

      <div class="assistant-chips">
        <button
          v-for="q in QUICK_INTENTS"
          :key="q"
          class="assistant-chip"
          :disabled="streaming"
          @click="send(q)"
        >{{ q }}</button>
      </div>

      <div v-if="streaming && stepState" class="assistant-step-bar" :class="'phase-' + stepState.phase" aria-live="polite">
        <span class="step-orb" aria-hidden="true"><i></i></span>
        <span class="step-label">{{ stepState.label }}</span>
        <span v-if="stepState.id > 1" class="step-count">{{ stepState.id }} 步</span>
      </div>

      <div ref="scrollEl" class="assistant-messages">
        <div v-if="!messages.length" class="assistant-empty">
          <div class="assistant-empty-title">想做什么，直接说就行</div>
          <div class="assistant-empty-sub">
            例如「带我找到切换模型的界面」「切换到 qwen3.5-plus」「帮我搭建一个技能」「帮我搭个工作流」「把知识库建起来」。
            我会直接带你过去或动手建好，改动前都会给你确认。
          </div>
        </div>

        <div v-for="(m, i) in messages" :key="m.id || i" class="assistant-msg" :class="m.role">
          <div v-if="m.content" class="assistant-text">{{ m.content }}</div>
          <div v-for="(tc, j) in (m.toolCalls || [])" :key="j" class="assistant-tool">
            <div class="at-head">
              <AppIcon :name="tc.approval ? 'shield' : 'tools'" :stroke-width="1.8" />
              <span>{{ toolLabel(tc.name) }}</span>
              <span v-if="tc.pending" class="at-pending"><span class="mini-dots"><i></i><i></i><i></i></span></span>
            </div>
            <div v-if="tc.approval && tc.approval.decision == null" class="at-approval">
              <div class="at-approval-title">{{ tc.approval.title }}</div>
              <div class="at-approval-sum">{{ tc.approval.summary }}</div>
              <div v-if="tc.approval.payload && tc.approval.payload.detail" class="at-approval-detail">
                <div v-for="(v, k) in tc.approval.payload.detail" :key="k" class="at-detail-row">
                  <code>{{ k }}</code><span>{{ fmtVal(v) }}</span>
                </div>
              </div>
              <div class="at-approval-foot">
                <button class="btn sm primary" :disabled="tc.approval.busy" @click="decide(tc, 'approve')">
                  {{ tc.approval.busy ? '提交中…' : '同意执行' }}
                </button>
                <button class="btn sm" :disabled="tc.approval.busy" @click="decide(tc, 'reject')">拒绝</button>
              </div>
            </div>
            <div v-else-if="tc.approval && tc.approval.decision === 'rejected'" class="at-resolved bad">已拒绝</div>
            <div v-else-if="tc.summary" class="at-summary" :class="{ bad: tc.ok === false }">{{ tc.summary }}</div>
            <button v-if="tc.ui" class="at-locate" @click="locate(tc.ui)">
              <AppIcon name="search" :stroke-width="1.8" /> 已定位到 {{ tc.ui.label || '对应界面' }} · 再看一次
            </button>
          </div>
        </div>
      </div>

      <div class="assistant-input-row">
        <textarea
          v-model="draft"
          rows="2"
          :placeholder="streaming ? '正在处理…' : '描述你想达成的目的，Enter 发送'"
          :disabled="streaming"
          @keydown.enter.exact.prevent="send()"
        ></textarea>
        <button v-if="streaming" class="assistant-send stop" title="停止" @click="stop">■</button>
        <button v-else class="assistant-send" :disabled="!draft.trim()" title="发送" @click="send()">
          <AppIcon name="send" :stroke-width="2" />
        </button>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref, computed, nextTick, watch } from 'vue'
import { api, streamPost } from '../api/client'
import AppIcon from './AppIcon.vue'
import BrandMark from './BrandMark.vue'
import { assistantOpen, emitNavigate, emitRefresh } from '../utils/setupBus'

const QUICK_INTENTS = [
  '带我找到切换模型的界面',
  '列出所有模型',
  '帮我搭建一个技能',
  '帮我搭建一个工作流',
  '帮我搭建知识库'
]
const TOOL_LABELS = {
  setup_status: '检查配置状态',
  setup_apply_scenario: '一键配置场景',
  setup_model: '创建同类模型',
  setup_tool: '开关工具',
  setup_mcp: '接入 MCP 模板',
  setup_kb: '知识库操作',
  setup_guide: '查询使用说明',
  setup_navigate: '定位界面',
  setup_list_items: '盘点已有内容',
  setup_switch_model: '切换默认模型',
  setup_skill: '搭建 / 管理技能',
  setup_workflow: '搭建 / 管理工作流',
  setup_kb_build: '搭建知识库'
}

const messages = ref([])
const draft = ref('')
const streaming = ref(false)
const stepState = ref(null)
const status = ref(null)
const scrollEl = ref(null)
let controller = null

const statusText = computed(() => {
  if (!status.value) return '软件内操作助手'
  if (!status.value.onboarding_done) return '未配置主模型 · 先填一个 API Key'
  const model = status.value.chat?.model || status.value.chat?.name || '已配置'
  return `当前模型：${model}`
})

function toolLabel(name) {
  return TOOL_LABELS[name] || name
}

function locate(ui) {
  if (ui && ui.route) emitNavigate(ui.route, ui.anchor, ui.label)
}

function fmtVal(v) {
  if (v === null || v === undefined) return ''
  return typeof v === 'object' ? JSON.stringify(v) : String(v)
}

function parseSummary(text) {
  if (!text) return { ok: true, summary: '', ui: null, refresh: '' }
  try {
    if (text.trim().startsWith('{')) {
      const obj = JSON.parse(text)
      return {
        ok: obj.ok !== false,
        summary: obj.summary || obj.error || '',
        ui: obj.ui || null,
        refresh: obj.refresh || ''
      }
    }
  } catch (e) {
    /* ignore */
  }
  return { ok: true, summary: String(text).slice(0, 300), ui: null, refresh: '' }
}

async function loadSession() {
  try {
    const res = await api.get('/assistant/session')
    status.value = res.status || null
    messages.value = (res.messages || []).map((m) => ({
      id: m.id,
      role: m.role,
      content: m.content || '',
      toolCalls: (m.tool_calls || []).map((tc) => {
        const p = parseSummary(tc.output || '')
        return {
          name: tc.name,
          pending: false,
          ok: p.ok,
          summary: p.summary,
          ui: p.ui,
          approval: null
        }
      })
    }))
    await scrollBottom()
  } catch (e) {
    /* ignore */
  }
}

async function scrollBottom() {
  await nextTick()
  if (scrollEl.value) scrollEl.value.scrollTop = scrollEl.value.scrollHeight
}

function toggle() {
  if (!assistantOpen.value) {
    assistantOpen.value = true
    loadSession()
  } else {
    assistantOpen.value = false
  }
}

async function stop() {
  if (!streaming.value) return
  try { await api.post('/assistant/stop') } catch (e) { /* ignore */ }
  if (controller) controller.abort()
}

function decide(tc, decision) {
  const ap = tc.approval
  if (!ap || ap.decision != null || ap.busy) return
  ap.busy = true
  api.post(`/approvals/${ap.id}`, { decision })
    .then(() => {
      ap.decision = decision === 'approve' ? 'approved' : 'rejected'
    })
    .catch((e) => {
      ap.decision = 'rejected'
      ap.error = e.message || String(e)
    })
    .finally(() => { ap.busy = false })
}

async function send(preset) {
  const content = String(preset !== undefined ? preset : draft.value).trim()
  if (!content || streaming.value) return
  draft.value = ''
  messages.value.push({ role: 'user', content, toolCalls: [] })
  const assistant = { role: 'assistant', content: '', toolCalls: [], streaming: true }
  messages.value.push(assistant)
  await scrollBottom()
  streaming.value = true
  stepState.value = { id: 0, phase: 'thinking', label: '正在思考…' }
  controller = new AbortController()
  let currentCall = null
  let navigated = false

  try {
    await streamPost('/assistant/chat', { content }, {
      onEvent(ev, d) {
        if (ev === 'step') {
          stepState.value = d
        } else if (ev === 'token') {
          assistant.content += d.text || d.delta || ''
          scrollBottom()
        } else if (ev === 'tool_call') {
          currentCall = { name: d.name || d.tool || '', pending: true, ok: true, summary: '', ui: null, approval: null }
          assistant.toolCalls.push(currentCall)
          scrollBottom()
        } else if (ev === 'tool_result') {
          const parsed = parseSummary(d.output || d.result || '')
          const hit = assistant.toolCalls.find((c) => c.name === (d.name || currentCall?.name) && c.pending) || currentCall
          if (hit) {
            hit.pending = false
            hit.ok = parsed.ok
            hit.summary = parsed.summary
            hit.ui = parsed.ui
          }
          if (parsed.ui) { navigated = true; locate(parsed.ui) }
          if (parsed.refresh) emitRefresh(parsed.refresh)
          scrollBottom()
        } else if (ev === 'approval') {
          const hit = currentCall || assistant.toolCalls[assistant.toolCalls.length - 1]
          if (hit) {
            hit.approval = { ...d, decision: null, busy: false }
            scrollBottom()
          }
        } else if (ev === 'approval_resolved') {
          const hit = assistant.toolCalls.find((c) => c.approval && c.approval.id === d.id)
          if (hit && hit.approval) hit.approval.decision = d.decision
        } else if (ev === 'error') {
          assistant.content += (assistant.content ? '\n' : '') + (d.message || '处理失败')
        } else if (ev === 'done') {
          assistant.streaming = false
          if (d.message) {
            assistant.content = d.message.content || assistant.content
            assistant.toolCalls = (d.message.tool_calls || []).map((tc) => {
              const p = parseSummary(tc.output || '')
              return { name: tc.name, pending: false, ok: p.ok, summary: p.summary, ui: p.ui, approval: null }
            })
            const uiCall = assistant.toolCalls.find((tc) => tc.ui)
            if (uiCall && !navigated) { navigated = true; locate(uiCall.ui) }
          }
          api.get('/assistant/status').then((st) => { status.value = st }).catch(() => {})
        }
      }
    }, { signal: controller.signal })
  } catch (e) {
    if (e.name !== 'AbortError') assistant.content += (assistant.content ? '\n' : '') + (e.message || String(e))
  } finally {
    assistant.streaming = false
    streaming.value = false
    stepState.value = null
    controller = null
    await scrollBottom()
  }
}

watch(assistantOpen, (v) => {
  if (v && !messages.value.length) loadSession()
})
</script>
