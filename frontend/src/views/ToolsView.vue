<template>
  <div class="page">
    <header class="page-head">
      <h2>工具</h2>
      <p class="page-sub">
        每个工具单独开关，保存后立即生效并持久化。只读类（列目录 / 读取 / 搜索 / 知识库检索）默认开启；写入类默认开启但每次调用前都会弹批准卡片；命令执行与浏览器默认关闭，需手动开启。关闭的工具不会出现在模型的工具列表和系统提示里。
      </p>
    </header>

    <div v-if="error" class="notice error">{{ error }}</div>

    <div v-if="loading" class="card"><div class="empty-tip">加载中…</div></div>
    <div v-else-if="tools.length === 0" class="card"><div class="empty-tip">还没有可用工具。</div></div>

    <template v-else>
      <div v-for="g in groups" :key="g.key" class="card">
        <h3>{{ g.label }} <span class="tag">{{ g.items.length }}</span></h3>
        <div v-for="t in g.items" :key="t.name" class="config-row tool-item">
          <span class="tool-ico" :class="{ on: t.enabled }"><AppIcon :name="toolIcon(t.name)" :stroke-width="1.8" /></span>
          <div class="config-main">
            <div class="config-name">
              {{ t.display_name }}
              <span class="tag">{{ t.name }}</span>
              <span v-if="t.danger" class="tag warn">谨慎</span>
              <span v-if="t.confirm" class="tag warn">每次确认</span>
              <span v-if="t.enabled && t.blocked_reason" class="tag warn">未生效</span>
            </div>
            <div class="config-meta">{{ t.description }}</div>
            <div v-if="t.enabled && t.blocked_reason" class="tool-blocked">
              {{ t.blocked_reason }}<template v-if="t.name === 'shell_exec'"> —— 去「设置 → 命令执行」里开启总开关并配置白名单后才会真正启用。</template>
            </div>
          </div>
          <label class="switch" :title="t.enabled ? '点击关闭' : '点击开启'">
            <input type="checkbox" :checked="t.enabled" :disabled="busy === t.name" @change="toggle(t)" />
            <span class="switch-track"><span class="switch-thumb"></span></span>
          </label>
        </div>
      </div>
    </template>

    <div class="card">
      <h3>说明</h3>
      <div class="config-meta">
        文件工具（列目录 / 读取 / 搜索 / 写入 / 删除 / 移动）只能访问「工作区」及你在设置里额外授权的目录；
        写文件（含新建）、删除、移动、生成交付物、执行命令、浏览器访问新域名与截图前都会弹出确认卡片（权限 / 工作方式 / 下一步 / 怎么做），
        写入前自动备份，改动可在对话任务面板或审计页撤销；新建文件等低风险操作可在当前会话内「批准并记住此类操作」，覆盖、删除、命令执行、访问新域名等高风险操作每次必问。
        命令执行默认关闭，需要先在设置里打开总开关并配置允许的命令名（如 git / python / npm）；危险命令永远直接拒绝。
        浏览器工具是五个独立工具（打开 / 点击 / 填写 / 截图 / 提取正文），默认全部关闭，使用独立会话（不碰你本机浏览器的登录状态）；产物生成会把 docx / xlsx / pptx / pdf / 图片直接写进工作区。
        MCP 工具（mcp_ 开头）来自「设置 → MCP 服务器」里接入的第三方服务：先在设置页连接成功才会出现在这里；未标记信任的 server 每次调用都会先弹批准卡片，可在设置页按 server 整体停用或标记信任。
        工具开关保存在本机数据库，重启后仍然生效。
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref, computed, onMounted } from 'vue'
import { api } from '../api/client'
import AppIcon from '../components/AppIcon.vue'
import { toolIcon } from '../utils/icons'

const CATEGORY_LABELS = [
  { key: 'files', label: '文件' },
  { key: 'dev', label: '开发与命令' },
  { key: 'search', label: '搜索' },
  { key: 'net', label: '网络与浏览器' },
  { key: 'desktop', label: '桌面操作' },
  { key: 'mcp', label: 'MCP 工具' },
  { key: 'compute', label: '计算' },
  { key: 'agent', label: '记忆、计划与产物' }
]

const tools = ref([])
const loading = ref(true)
const error = ref('')
const busy = ref('')

const groups = computed(() => {
  const order = CATEGORY_LABELS.map((c) => c.key)
  const byCat = new Map()
  for (const t of tools.value) {
    const key = order.includes(t.category) ? t.category : 'other'
    if (!byCat.has(key)) byCat.set(key, [])
    byCat.get(key).push(t)
  }
  const out = []
  for (const c of CATEGORY_LABELS) {
    if (byCat.has(c.key)) out.push({ key: c.key, label: c.label, items: byCat.get(c.key) })
  }
  if (byCat.has('other')) out.push({ key: 'other', label: '其它', items: byCat.get('other') })
  return out
})

async function load() {
  loading.value = true
  error.value = ''
  try {
    tools.value = await api.get('/tools')
  } catch (e) {
    error.value = e.message || String(e)
  } finally {
    loading.value = false
  }
}

async function toggle(t) {
  const next = !t.enabled
  busy.value = t.name
  error.value = ''
  try {
    const res = await api.patch(`/tools/${t.name}`, { enabled: next })
    Object.assign(t, res)
  } catch (e) {
    error.value = e.message || String(e)
  } finally {
    busy.value = ''
  }
}

onMounted(load)
</script>
