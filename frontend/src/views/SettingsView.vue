<template>
  <div class="page">
    <header class="page-head">
      <h2>设置</h2>
      <p class="page-sub">模型供应商、授权目录、命令执行和长期记忆都在这里管理。所有数据只保存在本机。</p>
    </header>

    <div v-if="message.text" class="notice" :class="message.type">{{ message.text }}</div>
    <div v-if="sec.text" class="notice" :class="sec.type">{{ sec.text }}</div>

    <div class="settings-quick-bar">
      <button class="btn sm" @click="openOnboarding">重新开始引导</button>
      <button class="btn sm" @click="toggleMode">{{ isNovice ? '展开高级设置' : '切换新手模式' }}</button>
    </div>

    <QuickSetupCard />

    <!-- 模型供应商 -->
    <div class="card" data-anchor="models">
      <h3>模型供应商（{{ configs.length }}）</h3>
      <div v-if="configs.length === 0" class="empty-tip">还没有配置，选一个下方的预设并填好 API Key 即可。</div>
      <div v-for="c in configs" :key="c.id" class="config-row">
        <div class="config-main">
          <div class="config-name">
            {{ c.name }}<span v-if="c.is_default" class="tag">默认</span><span v-if="c.kind && c.kind !== 'chat'" class="tag">{{ MODEL_KIND_LABELS[c.kind] || c.kind }}</span>
          </div>
          <div class="config-meta">
            {{ c.model }} · {{ c.base_url }}<br />
            Key {{ c.has_key ? c.api_key_masked : '未填写' }}
          </div>
        </div>
        <div class="config-actions">
          <button class="btn sm" :disabled="testingId === c.id" @click="test(c.id)">
            {{ testingId === c.id ? '测试中…' : '测试' }}
          </button>
          <button class="btn sm" @click="openEdit(c)">编辑</button>
          <button class="btn sm" :disabled="c.is_default" @click="setDefault(c.id)">设为默认</button>
          <button class="btn sm danger" @click="remove(c)">删除</button>
        </div>
      </div>
    </div>

    <div class="card" data-anchor="add-model">
      <h3>添加模型</h3>
      <div class="preset-groups">
        <div v-for="g in PRESET_GROUPS" :key="g.key" class="preset-group">
          <div class="preset-group-title">{{ g.label }}</div>
          <div class="presets">
            <button
              v-for="p in presetsOf(g.key)"
              :key="p.label"
              class="preset-chip"
              :class="{ active: form.base_url === p.base_url && form.model === p.model }"
              @click="applyPreset(p)"
            >
              {{ p.label }}
            </button>
          </div>
        </div>
      </div>
      <div class="form-grid">
        <label>名称<input v-model="form.name" placeholder="DeepSeek" /></label>
        <label>类型
          <AppSelect v-model="form.kind" :options="MODEL_KIND_OPTIONS" />
        </label>
        <label>模型名<input v-model="form.model" placeholder="deepseek-v4-flash" /></label>
        <label class="span-2">
          Base URL
          <input v-model="form.base_url" placeholder="https://api.deepseek.com/v1" />
          <span class="form-hint">OpenAI 兼容地址，如 https://api.deepseek.com/v1 或 https://ark.cn-beijing.volces.com/api/v3，系统自动拼接对应接口路径</span>
        </label>
        <label class="span-2">
          API Key
          <input v-model="form.api_key" type="password" placeholder="sk-..." autocomplete="off" />
        </label>
      </div>
      <div class="form-foot">
        <label class="check"><input v-model="form.is_default" type="checkbox" /> 设为默认</label>
        <button class="btn primary" :disabled="saving" @click="create">{{ saving ? '保存中…' : '保存' }}</button>
      </div>
    </div>

    <!-- 工作区与权限 -->
    <div class="card" data-anchor="workspace">
      <h3>工作区与授权目录</h3>
      <div class="config-meta">
        文件工具、命令执行、产物输出都被限制在这些目录内；越界路径会被直接拒绝。
      </div>
      <div class="form-grid">
        <label class="span-2">
          工作区根目录
          <input v-model="ws.root" placeholder="默认 data/workspace" />
        </label>
        <label class="span-2">
          额外授权目录（每行一个绝对路径）
          <textarea v-model="wsExtra" rows="3" placeholder="D:/projects/demo"></textarea>
        </label>
      </div>
      <div class="form-foot">
        <span class="config-meta">当前生效：{{ wsRootShown }}</span>
        <button class="btn primary" :disabled="secBusy" @click="saveWorkspace">{{ secBusy ? '保存中…' : '保存目录' }}</button>
      </div>
    </div>

    <!-- 命令执行（总开关与工具开关已合并） -->
    <div class="card advanced-only" data-anchor="shell">
      <h3>命令执行（shell_exec）</h3>
      <div class="config-meta">
        默认关闭。打开并保存后即同时开启工具，无需再去「工具」页；Agent 才能执行白名单里的命令；每条命令执行前仍会弹卡片展示完整命令，你可以修改后再执行。
        带管道、重定向、串联或命令替换的写法，以及 rm -rf、格式化、改系统配置等危险命令会被直接拒绝。
      </div>
      <div class="sec-shell-row">
        <label class="switch" :title="shell.enabled ? '点击关闭' : '点击开启'">
          <input type="checkbox" v-model="shell.enabled" />
          <span class="switch-track"><span class="switch-thumb"></span></span>
        </label>
        <span class="sec-shell-state">{{ shell.enabled ? '已开启命令执行总开关' : '命令执行已关闭' }}</span>
      </div>
      <div class="form-grid">
        <label class="span-2">
          允许的命令白名单（逗号或换行分隔，填可执行文件名）
          <textarea v-model="shellText" rows="3" placeholder="git, python, npm"></textarea>
          <span class="form-hint">只填命令名（如 git、python、npm、node），不要带路径或参数；不在名单里的命令一律拒绝</span>
        </label>
      </div>
      <div class="form-foot">
        <span class="config-meta">保存即生效，工具开关会自动同步</span>
        <button class="btn primary" :disabled="secBusy" @click="saveShell">{{ secBusy ? '保存中…' : '保存并开启' }}</button>
      </div>
    </div>

    <!-- MCP 服务器 -->
    <div class="card advanced-only" data-anchor="mcp">
      <div class="browser-head">
        <h3>MCP 服务器（{{ mcpServers.length }}）</h3>
        <button class="btn sm" @click="loadMcp">刷新</button>
      </div>
      <div class="config-meta">
        通过 MCP 标准协议接入第三方工具服务（本地 stdio 传输）：填启动命令与参数，连接成功后工具会出现在「工具」页的「MCP 工具」分组里，
        对话中即可调用。未标记「信任」的 server，其工具每次调用前都会弹批准卡片；server 进程按需启动、保持常驻，应用退出时一并关闭。
      </div>
      <div v-if="mcpServers.length === 0" class="empty-tip">
        还没有 MCP 服务器。例如文件系统 server：命令填 npx，参数每行一个：-y / @modelcontextprotocol/server-filesystem / D:/some/dir。
      </div>
      <div v-for="s in mcpServers" :key="s.id" class="config-row">
        <div class="config-main">
          <div class="config-name">
            {{ s.name }}
            <span class="tag" :class="{ warn: s.status === 'error' }">{{ MCP_STATUS_LABELS[s.status] || s.status }}</span>
            <span v-if="s.trusted" class="tag">信任</span>
            <span v-if="!s.enabled" class="tag warn">已停用</span>
          </div>
          <div class="config-meta">
            {{ s.command }} {{ (s.args || []).join(' ') }} · {{ s.tool_count }} 个工具
            <span v-if="s.status === 'error'"> · {{ s.error }}</span>
          </div>
        </div>
        <div class="config-actions">
          <label class="check" title="停用后其工具不会注册给 Agent">
            <input type="checkbox" :checked="s.enabled" @change="toggleMcpFlag(s, 'enabled', $event)" /> 启用
          </label>
          <label class="check" title="信任后该 server 的工具调用不再弹批准卡片">
            <input type="checkbox" :checked="s.trusted" @change="toggleMcpFlag(s, 'trusted', $event)" /> 信任
          </label>
          <button class="btn sm" :disabled="mcpBusy === s.id" @click="testMcp(s)">
            {{ mcpBusy === s.id ? '连接中…' : '连接 / 测试' }}
          </button>
          <button class="btn sm" @click="editMcp(s)">编辑</button>
          <button class="btn sm danger" @click="removeMcp(s)">删除</button>
        </div>
      </div>
      <div class="form-foot">
        <span class="config-meta">第一次使用请先点「连接 / 测试」，成功后该 server 的工具才会注册生效</span>
        <button class="btn primary" @click="openMcpAdd">添加 MCP 服务器</button>
      </div>
    </div>

    <!-- 上下文与成本治理 -->
    <div class="card advanced-only">
      <h3>上下文与成本治理</h3>
      <div class="config-meta">
        所有 token 与耗时都是<b>估算</b>（有模型返回的 usage 时以 usage 为准）；估算值会标注「估算」，不会伪装成精确值。
        治理指标可以在这里整体关闭，不强迫查看。
      </div>
      <div class="form-grid">
        <label>
          上下文窗口上限（token，0 = 按模型名自动匹配）
          <input v-model.number="gov.context_window" type="number" min="0" step="1000" placeholder="0" />
          <span class="form-hint">自动匹配是估算值；知道模型真实上限时请手动填写，超过真实窗口会被服务端截断或报错</span>
        </label>
        <label>
          自动压缩阈值（%，50–95）
          <input v-model.number="gov.auto_compact_pct" type="number" min="50" max="95" step="1" />
          <span class="form-hint">上下文占用达到该比例时自动压缩早期对话与大段工具输出，不弹窗打断</span>
        </label>
        <label>
          单步超时（秒，5–600）
          <input v-model.number="gov.step_timeout" type="number" min="5" max="600" step="5" />
          <span class="form-hint">单个工具执行超过该时长会暂停并询问：继续等待 / 跳过 / 中止</span>
        </label>
        <label>
          耗时校准系数（估算）
          <input :value="govInfo ? `× ${govInfo.factor}` : '—'" disabled />
          <span class="form-hint">
            按已回填的实际耗时自动校准；样本 {{ govInfo ? govInfo.samples.length : 0 }} 条（最近 20 次任务计划）
          </span>
        </label>
      </div>
      <div class="sec-shell-row">
        <label class="switch" :title="gov.saver_mode ? '点击关闭' : '点击开启'">
          <input type="checkbox" v-model="gov.saver_mode" />
          <span class="switch-track"><span class="switch-thumb"></span></span>
        </label>
        <span class="sec-shell-state">省 token 模式：{{ gov.saver_mode ? '已开启（更激进压缩历史，限制单次工具返回长度）' : '已关闭' }}</span>
      </div>
      <div class="gov-toggles">
        <label class="check"><input type="checkbox" v-model="gov.show_context" /> 显示上下文余量进度条</label>
        <label class="check"><input type="checkbox" v-model="gov.show_cost" /> 显示 token 消耗与预算</label>
        <label class="check"><input type="checkbox" v-model="gov.show_complexity" /> 显示复杂度提示</label>
      </div>
      <div class="form-foot">
        <span class="config-meta">默认：窗口自动 / 压缩 80% / 单步 60s；保存后立即生效</span>
        <button class="btn primary" :disabled="govBusy" @click="saveGovernance">{{ govBusy ? '保存中…' : '保存治理设置' }}</button>
      </div>
    </div>

    <!-- 长期记忆 -->
    <div class="card" data-anchor="memory">
      <div class="browser-head">
        <h3>长期记忆（{{ memories.length }}）</h3>
        <button class="btn sm" @click="loadMemories">刷新</button>
      </div>
      <div class="config-meta">
        你显式保存的偏好和事实（也可以让 Agent 用 remember 工具保存），每次对话都会注入系统提示；可以在这里查看和删除。
      </div>
      <div v-if="memories.length === 0" class="empty-tip">还没有长期记忆。比如可以记一条「回答默认用中文，先给结论」。</div>
      <div v-for="m in memories" :key="m.id" class="config-row">
        <div class="config-main">
          <div class="config-name">
            <span class="tag" :class="{ warn: m.kind === 'fact' }">{{ KIND_LABELS[m.kind] || m.kind }}</span>
            {{ m.content }}
          </div>
          <div class="config-meta">保存于 {{ fmtTime(m.created_at) }}</div>
        </div>
        <div class="config-actions">
          <button class="btn sm danger" @click="removeMemory(m)">删除</button>
        </div>
      </div>
      <div class="mem-add">
        <AppSelect v-model="memForm.kind" :options="MEM_KIND_OPTIONS" mini />
        <input v-model="memForm.content" maxlength="500" placeholder="例如：回答默认用中文，代码用 Python" @keydown.enter="addMemory" />
        <button class="btn primary" :disabled="!memForm.content.trim()" @click="addMemory">记住</button>
      </div>
    </div>

    <!-- 编辑 MCP 服务器 -->
    <div v-if="mcpEdit.open" class="modal-mask" @click.self="mcpEdit.open = false">
      <div class="modal-card">
        <div class="modal-head">
          <h3>{{ mcpEdit.id ? '编辑 MCP 服务器' : '添加 MCP 服务器' }}</h3>
          <button class="icon-btn" @click="mcpEdit.open = false"><AppIcon name="close" :stroke-width="2" /></button>
        </div>
        <div class="modal-field">
          <label>名称</label>
          <input v-model="mcpEdit.name" maxlength="40" placeholder="filesystem" />
        </div>
        <div class="modal-field">
          <label>启动命令</label>
          <input v-model="mcpEdit.command" placeholder="npx / uvx / python / node" />
          <div class="modal-sub">只填可执行命令，参数放下一栏；命令必须在本机能直接运行</div>
        </div>
        <div class="modal-field">
          <label>启动参数（每行一个）</label>
          <textarea v-model="mcpEdit.args" rows="3" placeholder="-y&#10;@modelcontextprotocol/server-filesystem&#10;D:/some/dir"></textarea>
        </div>
        <div class="modal-field">
          <label>环境变量 KEY=VALUE（每行一个，可选）</label>
          <textarea v-model="mcpEdit.env" rows="2" placeholder="API_KEY=xxx"></textarea>
        </div>
        <div class="modal-field">
          <label>工作目录（可选）</label>
          <input v-model="mcpEdit.cwd" placeholder="留空使用默认" />
        </div>
        <div class="modal-foot">
          <label class="check" style="margin-right: auto">
            <input type="checkbox" v-model="mcpEdit.enabled" /> 启用
          </label>
          <label class="check" style="margin-right: 12px" title="信任后该 server 的工具调用不再弹批准卡片">
            <input type="checkbox" v-model="mcpEdit.trusted" /> 信任
          </label>
          <button class="btn" @click="mcpEdit.open = false">取消</button>
          <button class="btn primary" :disabled="mcpEdit.saving" @click="saveMcp">
            {{ mcpEdit.saving ? '保存中…' : '保存' }}
          </button>
        </div>
      </div>
    </div>

    <!-- 编辑模型配置 -->
    <div v-if="editing.open" class="modal-mask" @click.self="editing.open = false">
      <div class="modal-card">
        <div class="modal-head">
          <h3>编辑模型配置</h3>
          <button class="icon-btn" @click="editing.open = false"><AppIcon name="close" :stroke-width="2" /></button>
        </div>
        <div class="modal-field">
          <label>名称</label>
          <input v-model="editing.name" maxlength="80" placeholder="DeepSeek" />
        </div>
        <div class="modal-field">
          <label>模型名</label>
          <input v-model="editing.model" maxlength="120" placeholder="deepseek-chat" />
        </div>
        <div class="modal-field">
          <label>Base URL</label>
          <input v-model="editing.base_url" maxlength="300" placeholder="https://api.deepseek.com/v1" />
        </div>
        <div class="modal-field">
          <label>API Key</label>
          <input v-model="editing.api_key" type="password" placeholder="留空表示不修改" autocomplete="off" />
          <div class="modal-sub">当前：{{ editing.has_key ? editing.masked : '未填写' }}；只有填写新 Key 时才会替换。</div>
        </div>
        <div class="modal-foot">
          <label class="check" style="margin-right: auto">
            <input v-model="editing.is_default" type="checkbox" :disabled="editing.wasDefault" /> 设为默认
          </label>
          <button class="btn" @click="editing.open = false">取消</button>
          <button class="btn primary" :disabled="editing.saving" @click="saveEdit">
            {{ editing.saving ? '保存中…' : '保存' }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { reactive, ref, computed, onMounted, watch } from 'vue'
import { api } from '../api/client'
import AppIcon from '../components/AppIcon.vue'
import AppSelect from '../components/AppSelect.vue'
import QuickSetupCard from '../components/QuickSetupCard.vue'
import { confirmDialog } from '../utils/confirm'
import { isNovice, setAppMode } from '../utils/appMode'
import { openOnboarding, uiRefresh } from '../utils/setupBus'

const MODEL_KIND_OPTIONS = [
  { value: 'chat', label: '对话模型' },
  { value: 'embedding', label: '向量模型（知识库混合检索用）' },
  { value: 'vision', label: '视觉模型（桌面截屏用）' }
]
const MEM_KIND_OPTIONS = [
  { value: 'preference', label: '偏好' },
  { value: 'fact', label: '事实' },
  { value: 'note', label: '备注' }
]

const PRESET_GROUPS = [
  { key: 'chat', label: '对话模型' },
  { key: 'embedding', label: '向量模型（知识库混合检索）' },
  { key: 'vision', label: '视觉模型（桌面截屏理解）' }
]

const DS = 'https://api.deepseek.com/v1'
const QWEN = 'https://dashscope.aliyuncs.com/compatible-mode/v1'
const GLM = 'https://open.bigmodel.cn/api/paas/v4'
const MOONSHOT = 'https://api.moonshot.cn/v1'
const SILICON = 'https://api.siliconflow.cn/v1'
const ARK = 'https://ark.cn-beijing.volces.com/api/v3'
const HUNYUAN = 'https://api.hunyuan.cloud.tencent.com/v1'

const PRESETS = [
  // 对话模型
  { label: 'DeepSeek', name: 'DeepSeek', base_url: DS, model: 'deepseek-v4-flash', group: 'chat' },
  { label: 'DeepSeek V4 Pro', name: 'DeepSeek V4 Pro', base_url: DS, model: 'deepseek-v4-pro', group: 'chat' },
  { label: '通义千问', name: '通义千问', base_url: QWEN, model: 'qwen3.5-plus', group: 'chat' },
  { label: '智谱 GLM', name: '智谱 GLM', base_url: GLM, model: 'glm-5.1', group: 'chat' },
  { label: 'Kimi', name: 'Kimi', base_url: MOONSHOT, model: 'kimi-k2.6', group: 'chat' },
  { label: '豆包·火山方舟', name: '豆包', base_url: ARK, model: 'doubao-seed-2-2-turbo-261215', group: 'chat' },
  { label: '腾讯混元', name: '腾讯混元', base_url: HUNYUAN, model: 'hunyuan-turbos-latest', group: 'chat' },
  { label: '腾讯 TokenHub', name: '腾讯 TokenHub', base_url: 'https://tokenhub.tencentmaas.com/v1', model: 'hy3-preview', group: 'chat' },
  { label: '百度千帆', name: '百度千帆', base_url: 'https://qianfan.baidubce.com/v2', model: 'ernie-5.5-flash-preview', group: 'chat' },
  { label: 'MiniMax', name: 'MiniMax', base_url: 'https://api.minimaxi.com/v1', model: 'MiniMax-M2.7', group: 'chat' },
  { label: '阶跃星辰', name: '阶跃星辰', base_url: 'https://api.stepfun.com/v1', model: 'step-5', group: 'chat' },
  { label: '硅基流动', name: '硅基流动', base_url: SILICON, model: 'deepseek-ai/DeepSeek-V3', group: 'chat' },
  { label: 'OpenAI', name: 'OpenAI', base_url: 'https://api.openai.com/v1', model: 'gpt-4o-mini', group: 'chat' },
  // 向量模型
  { label: '通义千问向量', name: '通义千问向量', base_url: QWEN, model: 'text-embedding-v4', group: 'embedding' },
  { label: '智谱 GLM 向量', name: '智谱 GLM 向量', base_url: GLM, model: 'embedding-3', group: 'embedding' },
  { label: '硅基流动向量', name: '硅基流动向量', base_url: SILICON, model: 'BAAI/bge-m3', group: 'embedding' },
  { label: '腾讯混元向量', name: '腾讯混元向量', base_url: HUNYUAN, model: 'hunyuan-embedding', group: 'embedding' },
  // 视觉模型
  { label: '通义千问 qwen4-max', name: '通义千问视觉', base_url: QWEN, model: 'qwen4-max', group: 'vision' },
  { label: '智谱 GLM 视觉', name: '智谱 GLM 视觉', base_url: GLM, model: 'glm-5v-turbo', group: 'vision' },
  { label: '腾讯混元视觉', name: '腾讯混元视觉', base_url: HUNYUAN, model: 'hunyuan-vision-latest', group: 'vision' },
  { label: '阶跃星辰视觉', name: '阶跃星辰视觉', base_url: 'https://api.stepfun.com/v1', model: 'step-3.7-flash', group: 'vision' }
]

function presetsOf(group) {
  return PRESETS.filter(p => p.group === group)
}

const MODEL_KIND_LABELS = { chat: '对话', embedding: '向量', vision: '视觉' }

const KIND_LABELS = { preference: '偏好', fact: '事实', note: '备注' }

const configs = ref([])
const saving = ref(false)
const testingId = ref(null)
const message = reactive({ text: '', type: 'info' })

const form = reactive({
  name: '',
  base_url: 'https://api.deepseek.com/v1',
  api_key: '',
  model: 'deepseek-v4-flash',
  kind: 'chat',
  is_default: true
})

const ws = reactive({ root: '', extra_roots: [] })
const wsExtra = ref('')
const shell = reactive({ enabled: false, allowlist: [] })
const shellText = ref('')
const sec = reactive({ text: '', type: 'info' })
const secBusy = ref(false)
const memories = ref([])
const memForm = reactive({ kind: 'preference', content: '' })
const gov = reactive({
  context_window: 0,
  auto_compact_pct: 80,
  step_timeout: 60,
  saver_mode: false,
  show_context: true,
  show_cost: true,
  show_complexity: true
})
const govInfo = ref(null)
const govBusy = ref(false)

// ---------------- MCP 服务器 ----------------

const MCP_STATUS_LABELS = { starting: '启动中', running: '运行中', stopped: '已停止', error: '连接出错' }
const mcpServers = ref([])
const mcpBusy = ref('')
const mcpEdit = reactive({
  open: false,
  id: null,
  name: '',
  command: '',
  args: '',
  env: '',
  cwd: '',
  enabled: true,
  trusted: false,
  saving: false
})

async function loadMcp() {
  try {
    mcpServers.value = await api.get('/mcp/servers')
  } catch (e) {
    notifySec(e.message || String(e), 'error')
  }
}

function openMcpAdd() {
  Object.assign(mcpEdit, {
    open: true, id: null, name: '', command: '', args: '', env: '', cwd: '',
    enabled: true, trusted: false, saving: false
  })
}

function editMcp(s) {
  Object.assign(mcpEdit, {
    open: true,
    id: s.id,
    name: s.name || '',
    command: s.command || '',
    args: (s.args || []).join('\n'),
    env: Object.entries(s.env || {}).map(([k, v]) => `${k}=${v}`).join('\n'),
    cwd: s.cwd || '',
    enabled: !!s.enabled,
    trusted: !!s.trusted,
    saving: false
  })
}

async function saveMcp() {
  if (!mcpEdit.name.trim() || !mcpEdit.command.trim()) {
    notifySec('名称和启动命令不能为空', 'error')
    return
  }
  mcpEdit.saving = true
  try {
    const body = {
      name: mcpEdit.name.trim(),
      command: mcpEdit.command.trim(),
      args: mcpEdit.args,
      env: mcpEdit.env,
      cwd: mcpEdit.cwd.trim(),
      enabled: !!mcpEdit.enabled,
      trusted: !!mcpEdit.trusted
    }
    if (mcpEdit.id) {
      await api.put(`/mcp/servers/${mcpEdit.id}`, body)
      notifySec('已保存；如果改过命令或参数，请点「连接 / 测试」刷新工具清单', 'success')
    } else {
      await api.post('/mcp/servers', body)
      notifySec('已添加；请点「连接 / 测试」建立连接并发现工具', 'success')
    }
    mcpEdit.open = false
    await loadMcp()
  } catch (e) {
    notifySec(e.message || String(e), 'error')
  } finally {
    mcpEdit.saving = false
  }
}

async function testMcp(s) {
  mcpBusy.value = s.id
  try {
    const res = await api.post(`/mcp/servers/${s.id}/test`)
    if (res.ok) notifySec(`连接成功，发现 ${res.tools.length} 个工具，已注册到「工具」页`, 'success')
    else notifySec(`连接失败：${res.error || '未知错误'}`, 'error')
  } catch (e) {
    notifySec(e.message || String(e), 'error')
  } finally {
    mcpBusy.value = ''
    loadMcp()
  }
}

async function toggleMcpFlag(s, flag, ev) {
  try {
    await api.patch(`/mcp/servers/${s.id}`, { [flag]: ev.target.checked })
    await loadMcp()
  } catch (e) {
    ev.target.checked = !ev.target.checked
    notifySec(e.message || String(e), 'error')
  }
}

async function removeMcp(s) {
  const okDel = await confirmDialog({
    title: '删除 MCP 服务器',
    message: `确定删除 MCP 服务器「${s.name}」？其注册的工具会一并移除，正在运行的 server 进程会被关闭。`,
    confirmText: '删除',
    danger: true
  })
  if (!okDel) return
  try {
    await api.del(`/mcp/servers/${s.id}`)
    await loadMcp()
    notifySec('已删除', 'success')
  } catch (e) {
    notifySec(e.message || String(e), 'error')
  }
}

const wsRootShown = computed(() => ws.root || '（使用默认 data/workspace）')

const editing = reactive({
  open: false,
  id: null,
  name: '',
  model: '',
  base_url: '',
  api_key: '',
  has_key: false,
  masked: '',
  is_default: false,
  wasDefault: false,
  saving: false
})

let messageTimer = null

function notify(text, type = 'info') {
  message.text = text
  message.type = type
  clearTimeout(messageTimer)
  if (text) {
    messageTimer = setTimeout(() => {
      if (message.text === text) message.text = ''
    }, 5000)
  }
}

function notifySec(text, type = 'info') {
  sec.text = text
  sec.type = type
  if (text) setTimeout(() => { if (sec.text === text) sec.text = '' }, 4500)
}

function toggleMode() {
  setAppMode(isNovice.value ? 'advanced' : 'novice')
}

function fmtTime(iso) {
  if (!iso) return '—'
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString('zh-CN', { hour12: false })
}

function applyPreset(p) {
  form.name = p.name
  form.base_url = p.base_url
  form.model = p.model
  form.kind = p.kind || p.group || 'chat'
}

async function load() {
  try {
    configs.value = await api.get('/model-configs')
  } catch (e) {
    notify(e.message || String(e), 'error')
  }
}

async function create() {
  if (!form.name.trim() || !form.model.trim()) {
    notify('名称和模型名不能为空', 'error')
    return
  }
  saving.value = true
  try {
    await api.post('/model-configs', { ...form })
    form.name = ''
    form.api_key = ''
    await load()
    notify('已保存，可以点「测试」验证连通性', 'success')
  } catch (e) {
    notify(e.message || String(e), 'error')
  } finally {
    saving.value = false
  }
}

async function setDefault(id) {
  try {
    await api.put(`/model-configs/${id}`, { is_default: true })
    await load()
    notify('已设为默认', 'success')
  } catch (e) {
    notify(e.message || String(e), 'error')
  }
}

function openEdit(c) {
  Object.assign(editing, {
    open: true,
    id: c.id,
    name: c.name || '',
    model: c.model || '',
    base_url: c.base_url || '',
    api_key: '',
    has_key: !!c.has_key,
    masked: c.api_key_masked || '',
    is_default: !!c.is_default,
    wasDefault: !!c.is_default,
    saving: false
  })
}

async function saveEdit() {
  if (!editing.name.trim() || !editing.model.trim() || !editing.base_url.trim()) {
    notify('名称、模型名和 Base URL 不能为空', 'error')
    return
  }
  editing.saving = true
  try {
    const body = {
      name: editing.name.trim(),
      model: editing.model.trim(),
      base_url: editing.base_url.trim()
    }
    if (editing.api_key.trim()) body.api_key = editing.api_key.trim()
    if (!editing.wasDefault && editing.is_default) body.is_default = true
    await api.put(`/model-configs/${editing.id}`, body)
    editing.open = false
    await load()
    notify('配置已更新', 'success')
  } catch (e) {
    notify(e.message || String(e), 'error')
  } finally {
    editing.saving = false
  }
}

async function remove(c) {
  const ok = await confirmDialog({
    title: '删除模型配置',
    message: `确定删除模型配置「${c.name}」？删除后如果它是默认配置，会自动把另一条同类型配置设为默认。`,
    confirmText: '删除',
    danger: true
  })
  if (!ok) return
  try {
    await api.del(`/model-configs/${c.id}`)
    await load()
    notify('已删除', 'success')
  } catch (e) {
    notify(e.message || String(e), 'error')
  }
}

async function test(id) {
  testingId.value = id
  notify('正在测试连通性…', 'info')
  try {
    const res = await api.post(`/model-configs/${id}/test`)
    if (res.ok) notify(`连接成功：${res.reply || ''}`, 'success')
    else notify(`连接失败：${res.error || '未知错误'}`, 'error')
  } catch (e) {
    notify(e.message || String(e), 'error')
  } finally {
    testingId.value = null
  }
}

// ---------------- 工作区 / 命令执行 / 长期记忆 ----------------

async function loadWorkspace() {
  try {
    const res = await api.get('/workspace/config')
    ws.root = res.root || ''
    ws.extra_roots = res.extra_roots || []
    wsExtra.value = ws.extra_roots.join('\n')
    Object.assign(shell, res.shell || { enabled: false, allowlist: [] })
    shellText.value = (shell.allowlist || []).join(', ')
  } catch (e) {
    notifySec(e.message || String(e), 'error')
  }
}

async function saveWorkspace() {
  secBusy.value = true
  try {
    const extra = wsExtra.value.split('\n').map((s) => s.trim()).filter(Boolean)
    const res = await api.put('/workspace/config', { root: ws.root.trim(), extra_roots: extra })
    ws.root = res.root
    ws.extra_roots = res.extra_roots || []
    wsExtra.value = ws.extra_roots.join('\n')
    notifySec('授权目录已保存', 'success')
  } catch (e) {
    notifySec(e.message || String(e), 'error')
  } finally {
    secBusy.value = false
  }
}

async function saveShell() {
  const allowlist = shellText.value.split(/[,，\n]/).map((s) => s.trim()).filter(Boolean)
  if (shell.enabled && allowlist.length === 0) {
    notifySec('开启命令执行时至少需要一条允许的命令名', 'error')
    return
  }
  secBusy.value = true
  try {
    const res = await api.post('/setup/shell', { enabled: shell.enabled, allowlist })
    Object.assign(shell, res.shell)
    shellText.value = (res.shell.allowlist || []).join(', ')
    notifySec(
      res.enabled ? '命令执行已开启并生效（工具开关已自动同步）' : '命令执行已关闭',
      'success'
    )
  } catch (e) {
    notifySec(e.message || String(e), 'error')
  } finally {
    secBusy.value = false
  }
}

async function loadMemories() {
  try {
    memories.value = await api.get('/memories')
  } catch (e) {
    notifySec(e.message || String(e), 'error')
  }
}

async function addMemory() {
  const content = memForm.content.trim()
  if (!content) return
  try {
    await api.post('/memories', { content, kind: memForm.kind })
    memForm.content = ''
    await loadMemories()
    notifySec('已记住，之后的对话都会带上', 'success')
  } catch (e) {
    notifySec(e.message || String(e), 'error')
  }
}

async function removeMemory(m) {
  try {
    await api.del(`/memories/${m.id}`)
    await loadMemories()
    notifySec('已删除', 'success')
  } catch (e) {
    notifySec(e.message || String(e), 'error')
  }
}

async function loadGovernance() {
  try {
    const res = await api.get('/governance/config')
    Object.assign(gov, res.config || {})
    govInfo.value = res.duration || null
  } catch (e) {
    notifySec(e.message || String(e), 'error')
  }
}

async function saveGovernance() {
  const pct = Math.min(95, Math.max(50, Math.round(Number(gov.auto_compact_pct) || 80)))
  const timeout = Math.min(600, Math.max(5, Math.round(Number(gov.step_timeout) || 60)))
  const win = Math.max(0, Math.round(Number(gov.context_window) || 0))
  govBusy.value = true
  try {
    const res = await api.put('/governance/config', {
      context_window: win,
      auto_compact_pct: pct,
      step_timeout: timeout,
      saver_mode: !!gov.saver_mode,
      show_context: !!gov.show_context,
      show_cost: !!gov.show_cost,
      show_complexity: !!gov.show_complexity
    })
    Object.assign(gov, res.config || {})
    notifySec('治理设置已保存', 'success')
  } catch (e) {
    notifySec(e.message || String(e), 'error')
  } finally {
    govBusy.value = false
  }
}

onMounted(() => {
  load()
  loadWorkspace()
  loadMemories()
  loadGovernance()
  loadMcp()
})

watch(uiRefresh, () => {
  load()
  loadMcp()
  loadMemories()
})
</script>
