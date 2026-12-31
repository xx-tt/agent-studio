<template>
  <div class="chat-page">
    <aside class="session-panel" :style="{ width: sessionWidth + 'px' }">
      <div class="session-panel-head">
        <span class="session-panel-title">对话</span>
        <button class="btn sm" :disabled="creating || streaming" @click="newSession">＋ 新对话</button>
      </div>
      <div v-if="sessions.length > 6" class="session-search">
        <input v-model="sessionQuery" placeholder="按标题搜索对话" aria-label="按标题搜索对话" />
      </div>
      <div v-if="sessions.length === 0" class="empty-tip">还没有对话，点上方“新对话”开始。</div>
      <div v-else-if="filteredSessions.length === 0" class="empty-tip">没有匹配「{{ sessionQuery }}」的对话。</div>
      <div class="session-list">
        <div
          v-for="s in filteredSessions"
          :key="s.id"
          class="session-item"
          :class="{ active: s.id === currentId }"
          @click="selectSession(s.id)"
        >
          <div class="session-main">
            <input
              v-if="renamingId === s.id"
              v-model="renameText"
              class="session-rename-input"
              maxlength="80"
              @click.stop
              @keydown.enter.prevent="commitRename(s)"
              @keydown.esc.prevent="cancelRename"
              @blur="commitRename(s)"
            />
            <span v-else class="session-title" title="双击重命名" @dblclick.stop="startRename(s)">{{ s.title }}</span>
            <span class="session-time">{{ formatTime(s.updated_at || s.created_at) }}</span>
          </div>
          <button class="icon-btn" title="重命名对话" aria-label="重命名对话" @click.stop="startRename(s)"><AppIcon name="edit" :stroke-width="1.9" /></button>
          <button class="icon-btn" title="删除对话" aria-label="删除对话" @click.stop="removeSession(s)"><AppIcon name="close" :stroke-width="2" /></button>
        </div>
      </div>
    </aside>
    <ResizeHandle
      side="left"
      :width="sessionWidth"
      :min="180"
      :max="420"
      :default-width="248"
      label="对话列表宽度"
      @update:width="setSessionWidth"
      @dragend="saveSessionWidth"
      @reset="resetSessionWidth"
    />

    <section class="chat-panel">
      <header class="chat-top">
        <div class="chat-top-title">{{ currentTitle }}</div>
        <div class="chat-top-right">
          <div class="chat-top-sub">
            <span class="dot" :class="{ busy: streaming }"></span>
            <transition name="swap" mode="out-in">
              <span :key="topStatus">{{ topStatus }}</span>
            </transition>
          </div>
          <button v-if="currentId" class="btn sm" :class="{ active: taskOpen }" title="查看任务目标、计划、产物与改动" @click="toggleTaskPanel">
            <AppIcon name="plan" :stroke-width="1.9" /> 任务
          </button>
          <button v-if="currentId" class="btn sm" title="把这次流程保存为可复用工作流" @click="openWorkflowModal">
            <AppIcon name="workflow" :stroke-width="1.9" /> 存为工作流
          </button>
        </div>
      </header>

      <div ref="scroller" class="messages" @scroll.passive="onScroll">
        <div v-if="hasMoreMessages" class="load-more-row">
          <button class="btn sm" :disabled="loadingMore" @click="loadEarlier">
            {{ loadingMore ? '加载中…' : '加载更早的消息' }}
          </button>
        </div>
        <div v-if="messages.length === 0" class="welcome">
          <div class="welcome-mark"><BrandMark /></div>
          <div class="welcome-title">有什么可以帮你？</div>
          <div class="welcome-sub">
            可以让我读写工作区文件、跑数据分析、生成 PPT / Word / Excel / PDF、操作网页、管理知识库；
            写操作会先请你确认，工具可在「工具」页开关。
          </div>
          <div class="suggestions">
            <button v-for="s in suggestions" :key="s" class="suggestion" @click="useSuggestion(s)">{{ s }}</button>
          </div>
        </div>

        <div v-for="m in messages" :key="m._k" class="msg" :class="m.role">
          <!-- 用户消息：右对齐的弱化卡片（中性灰底、无强调色，右侧保留「你」小标签；超过 2 行默认折叠，可展开回看；下方带复制/引用） -->
          <template v-if="m.role === 'user'">
            <div class="user-body">
              <div class="user-bubble">
                <div
                  class="user-text"
                  :class="{ clamped: userClamped(m) }"
                  :title="userClamped(m) ? m.content : ''"
                  :data-ukey="m._k"
                >{{ m.content }}</div>
              </div>
              <div v-if="userOverflow[m._k]" class="user-fold-ctrl">
                <span v-if="!expandedUsers.has(m._k)" class="user-fold-note">已折叠 · 共 {{ m.content.length }} 字</span>
                <button
                  class="user-toggle"
                  :aria-expanded="expandedUsers.has(m._k) ? 'true' : 'false'"
                  :aria-label="expandedUsers.has(m._k) ? '收起这条用户消息' : '展开这条用户消息的完整内容'"
                  @click="toggleUser(m)"
                >{{ expandedUsers.has(m._k) ? '收起' : '展开' }}</button>
              </div>
              <div class="msg-actions user-actions">
                <button class="link-btn act-btn" :class="{ done: copied === m._k + ':u' }" title="复制这条消息" @click="copyUser(m)">
                  <AppIcon :name="copied === m._k + ':u' ? 'check' : 'copy'" :stroke-width="2" />
                  <span>{{ copied === m._k + ':u' ? '已复制' : '复制' }}</span>
                </button>
                <button class="link-btn act-btn" title="引用到输入框" @click="quoteUser(m)">
                  <AppIcon name="quote" :stroke-width="2" />
                  <span>引用</span>
                </button>
              </div>
            </div>
            <span class="user-mark" aria-hidden="true">你</span>
          </template>
          <template v-else>
          <div class="avatar assistant" aria-hidden="true"><BrandMark /></div>
          <div class="msg-col">
            <div class="bubble" :class="{ streaming: m.streaming && m.content }">
                <template v-for="tc in m.toolCalls || []" :key="tc.id">
                  <!-- 执行中：图标 + 专属微动效 + 卡片扫光；需要确认时下方出现审批卡片 -->
                  <div v-if="tc.pending" class="tool-card pending" :data-tool="tc.name">
                    <div class="tool-row">
                      <span class="tool-icon">
                        <AppIcon :name="toolIcon(tc.name)" :stroke-width="1.8" />
                      </span>
                      <span class="tool-tag">{{ toolLabel(tc.name) }}</span>
                      <code class="tool-args">{{ shortArgs(tc.args) }}</code>
                      <span class="tool-state pending">
                        {{ pendingText(tc) }}<span class="mini-dots"><i></i><i></i><i></i></span>
                      </span>
                    </div>
                    <span class="tool-sweep" aria-hidden="true"></span>

                    <div v-if="tc.approval && tc.approval.decision == null" class="approval-card">
                      <div class="approval-head">
                        <span class="approval-ico"><AppIcon :name="approvalIcon(tc.approval.kind)" :stroke-width="1.9" /></span>
                        <div class="approval-titles">
                          <div class="approval-title">{{ tc.approval.title }}</div>
                          <div class="approval-sub">{{ tc.approval.summary }}</div>
                        </div>
                      </div>

                      <!-- 批准四要素：权限 / 工作方式 / 下一步 / 怎么做 -->
                      <div class="approval-four">
                        <div class="ap-row">
                          <span class="ap-key">权限</span>
                          <span class="ap-val">
                            <span class="ap-perm">{{ tc.approval.payload.permission || '确认' }}</span>
                            <span v-if="tc.approval.payload.risk === 'low'" class="ap-risk low">低风险 · 本会话可记住</span>
                            <span v-else class="ap-risk high">高风险 · 每次都要确认</span>
                          </span>
                        </div>
                        <div class="ap-row">
                          <span class="ap-key">工作方式</span>
                          <span class="ap-val"><code class="ap-method">{{ tc.approval.payload.method || tc.approval.kind }}</code></span>
                        </div>
                        <div class="ap-row">
                          <span class="ap-key">下一步</span>
                          <span class="ap-val">{{ tc.approval.payload.next || tc.approval.summary }}</span>
                        </div>
                      </div>
                      <div class="ap-how">
                      <label class="approval-label ap-how-label">怎么做（确认前可编辑）</label>

                      <template v-if="tc.approval.kind === 'file_write'">
                        <div class="approval-file">
                          <AppIcon name="file" :stroke-width="1.8" />
                          <code>{{ tc.approval.payload.path }}</code>
                          <span v-if="tc.approval.payload.size_before != null" class="approval-dim">
                            {{ formatSize(tc.approval.payload.size_before) }} → {{ formatSize(tc.approval.payload.size_after) }}
                          </span>
                        </div>
                        <div v-if="tc.approval.payload.diff" class="diff-view">
                          <div v-for="(line, i) in diffLines(tc.approval.payload.diff)" :key="i" class="diff-line" :class="line.cls">{{ line.text || ' ' }}</div>
                        </div>
                        <div v-else-if="tc.approval.payload.detail" class="approval-note">{{ tc.approval.payload.detail }}</div>
                      </template>

                      <template v-else-if="tc.approval.kind === 'file_delete' || tc.approval.kind === 'file_move'">
                        <div class="approval-file">
                          <AppIcon :name="tc.approval.kind === 'file_delete' ? 'trash' : 'move'" :stroke-width="1.8" />
                          <code v-if="tc.approval.kind === 'file_move'">{{ tc.approval.payload.src }} → {{ tc.approval.payload.dst }}</code>
                          <code v-else>{{ tc.approval.payload.path }}</code>
                          <span v-if="tc.approval.payload.size != null" class="approval-dim">{{ formatSize(tc.approval.payload.size) }}</span>
                        </div>
                        <div class="approval-note">{{ tc.approval.payload.detail || '' }}</div>
                      </template>

                      <template v-else-if="tc.approval.kind === 'shell'">
                        <label class="approval-label">命令（确认前可编辑）</label>
                        <textarea v-model="tc.approval.editCommand" class="approval-input mono" rows="2" spellcheck="false"></textarea>
                        <div class="approval-row">
                          <div>
                            <label class="approval-label">工作目录</label>
                            <input v-model="tc.approval.editCwd" class="approval-input mono" spellcheck="false" />
                          </div>
                        </div>
                        <div class="approval-note">{{ tc.approval.payload.note }}</div>
                      </template>

                      <template v-else-if="tc.approval.kind === 'plan'">
                        <label class="approval-label">目标</label>
                        <input v-model="tc.approval.editGoal" class="approval-input" />
                        <label class="approval-label">步骤（可修改、删除或添加，确认后按此执行）</label>
                        <div class="plan-edit-list">
                          <div v-for="(s, i) in tc.approval.editSteps" :key="i" class="plan-edit-row">
                            <span class="plan-edit-no">{{ i + 1 }}</span>
                            <input v-model="s.text" class="approval-input" placeholder="这一步做什么" />
                            <input v-model="s.tool" class="approval-input plan-edit-tool" placeholder="工具（可选）" title="这一步计划使用的工具名，如 fs_read / create_artifact；留空则按需要选择" />
                            <button class="icon-btn always" title="删除该步" @click="tc.approval.editSteps.splice(i, 1)">×</button>
                          </div>
                          <button class="link-btn" @click="tc.approval.editSteps.push({ text: '', tool: '' })">＋ 添加一步</button>
                        </div>
                        <div v-if="tc.approval.payload.est_total" class="approval-est">
                          预计总耗时 <b>{{ tc.approval.payload.est_total.text }}</b><em class="est-tag">估算</em>
                          <span class="approval-est-more">按步骤内容估算；修改步骤后以确认后的重新估算为准，实际耗时会回填用于校准</span>
                        </div>
                        <div class="approval-note">{{ tc.approval.payload.note }}</div>
                      </template>

                      <template v-else-if="tc.approval.kind === 'network'">
                        <div class="approval-file">
                          <AppIcon name="http" :stroke-width="1.8" />
                          <code>{{ tc.approval.payload.url || tc.approval.payload.host }}</code>
                        </div>
                        <div class="approval-note">{{ tc.approval.payload.note || '' }}</div>
                      </template>

                      <div v-else class="approval-note">{{ tc.approval.payload.detail || tc.approval.payload.note || tc.approval.payload.url || '' }}</div>
                      </div>

                      <div v-if="tc.approval.error" class="approval-error">{{ tc.approval.error }}</div>
                      <div class="approval-actions">
                        <button class="btn sm" :disabled="tc.approval.busy" @click="decideApproval(tc, 'reject')">拒绝</button>
                        <button class="btn sm primary" :disabled="tc.approval.busy" @click="decideApproval(tc, 'approve')">
                          {{ tc.approval.busy ? '提交中…' : (tc.approval.kind === 'shell' ? '批准并执行' : tc.approval.kind === 'plan' ? '确认计划并执行' : '批准') }}
                        </button>
                        <button
                          v-if="tc.approval.payload.remember_key"
                          class="btn sm"
                          :disabled="tc.approval.busy"
                          title="本会话内不再询问同类低风险操作"
                          @click="decideApproval(tc, 'approve_remember')"
                        >批准并记住此类操作</button>
                      </div>
                      <div v-if="tc.approval.payload.remember_key" class="approval-note approval-remember-note">
                        「记住」只在当前会话内对同类低风险操作生效（如新建/追加文件）；覆盖、删除、移动、命令执行、访问新域名仍会每次询问。
                      </div>
                    </div>
                    <div v-else-if="tc.approval && tc.approval.decision === 'rejected'" class="approval-resolved rejected">已拒绝该操作</div>
                    <div v-else-if="tc.approval && tc.approval.decision === 'approved'" class="approval-resolved approved">
                      {{ tc.approval.remembered ? '已同意并记住此类操作（本会话内不再询问）' : '已同意，正在执行…' }}
                    </div>
                  </div>

                  <!-- 完成 / 失败：一行摘要，点开看结构化结果 -->
                  <details v-else class="tool-card done" :class="{ error: isFailed(tc) }">
                    <summary class="tool-row">
                      <span class="tool-icon">
                        <AppIcon :name="toolIcon(tc.name)" :stroke-width="1.8" />
                      </span>
                      <span class="tool-tag">{{ toolLabel(tc.name) }}</span>
                      <code class="tool-args">{{ toolBrief(tc) }}</code>
                      <button v-if="quickPreview(tc)" class="tool-quick" title="预览产物" @click.stop.prevent="openPreview(quickPreview(tc))">
                        <AppIcon name="eye" :stroke-width="2" /> 预览
                      </button>
                      <span class="tool-state">
                        <AppIcon
                          class="state-ico"
                          :class="stateClass(tc)"
                          :name="stateClass(tc) === 'ico-check' ? 'check' : 'alert'"
                          :stroke-width="2"
                        />
                        {{ stateText(tc) }}<template v-if="tc.duration_ms != null"> · {{ formatDuration(tc.duration_ms) }}</template>
                      </span>
                      <AppIcon class="tool-chevron" name="chevron" :stroke-width="2" />
                    </summary>
                    <div class="tool-detail">
                      <ToolResult
                        :tc="tc"
                        :rolled-ids="rolledIds"
                        @preview="openPreview"
                        @undo="undoChange"
                        @resume-plan="resumePlan"
                      />
                    </div>
                  </details>
                </template>

                <!-- 模型思考中：轨道弧 + 菱形核心 + 轮播文案 + 计时 -->
                <div v-if="m.thinking" class="think-bar" aria-live="polite">
                  <span class="think-orb" aria-hidden="true">
                    <svg viewBox="0 0 24 24" fill="none">
                      <circle class="orb-track" cx="12" cy="12" r="9" />
                      <circle class="orb-arc" cx="12" cy="12" r="9" />
                      <g transform="rotate(45 12 12)"><rect class="orb-core" x="9.4" y="9.4" width="5.2" height="5.2" rx="1.7" /></g>
                    </svg>
                  </span>
                  <transition name="swap" mode="out-in">
                    <span :key="thinkLabel(m)" class="think-text">{{ thinkLabel(m) }}</span>
                  </transition>
                  <span v-if="thinkSecs(m)" class="think-time">{{ thinkSecs(m) }}</span>
                </div>

                <button
                  v-if="m.compressed && !m.streaming && showContext"
                  class="compressed-note"
                  title="点击查看压缩了什么、原文在哪"
                  @click="openCompression(m.compressed)"
                >
                  <AppIcon name="file" :stroke-width="1.8" />
                  <span>{{ compressedText(m.compressed) }}</span>
                  <span class="compressed-more">查看详情</span>
                </button>

                <div v-if="m.content" class="md" :class="{ 'is-streaming': m.streaming }" v-html="renderMd(m.content)" @click="onMdClick"></div>

                <div v-if="m.sources && m.sources.length && !m.streaming" class="sources-block">
                  <div class="sources-title">
                    <AppIcon name="knowledge" :stroke-width="1.8" /> 参考来源（知识库）
                  </div>
                  <div v-for="s in m.sources" :key="s.n" class="source-item">
                    <div class="source-head">
                      <span class="source-n">[{{ s.n }}]</span>
                      <span class="source-doc">{{ s.doc }}</span>
                      <span class="source-chunk">第 {{ s.chunk }} 段</span>
                      <span class="source-copy">
                        <CopyButton :text="s.text" variant="mini" title="复制该段来源" />
                      </span>
                    </div>
                    <div class="source-text">{{ s.text }}</div>
                  </div>
                </div>

                <div v-if="m.stopped && !m.streaming && !m.content && !(m.toolCalls || []).length" class="stopped-note">
                  已停止生成
                </div>
            </div>

            <div
              v-if="!m.streaming && (m.content || (m.toolCalls || []).length)"
              class="msg-foot"
            >
              <div class="msg-actions">
                <button class="link-btn act-btn" :class="{ done: copied === m._k + ':raw' }" title="复制原始回答（Markdown）" @click="copyRaw(m)">
                  <AppIcon :name="copied === m._k + ':raw' ? 'check' : 'copy'" :stroke-width="2" />
                  <span>{{ copied === m._k + ':raw' ? '已复制' : '复制' }}</span>
                </button>
                <button v-if="m.content" class="link-btn act-btn" :class="{ done: copied === m._k + ':plain' }" title="复制纯文本（去掉 Markdown 标记）" @click="copyPlain(m)">
                  <AppIcon :name="copied === m._k + ':plain' ? 'check' : 'file'" :stroke-width="2" />
                  <span>{{ copied === m._k + ':plain' ? '已复制' : '纯文本' }}</span>
                </button>
                <button v-if="m.content" class="link-btn act-btn" title="引用到输入框" @click="quote(m)">
                  <AppIcon name="quote" :stroke-width="2" />
                  <span>引用</span>
                </button>
                <button v-if="m.id && m.toolCalls && m.toolCalls.length" class="link-btn act-btn" @click="openWorkflowFromMessage(m)">
                  <AppIcon name="workflow" :stroke-width="2" />
                  <span>存为工作流</span>
                </button>
              </div>
              <span v-if="metaLine(m)" class="msg-meta" :title="metaTitle(m)">{{ metaLine(m) }}</span>
            </div>

            <details v-if="m.usage && showCost" class="cost-line">
              <summary class="cost-summary">
                本次 {{ fmtTok(tokensOf(m.usage)) }} token<template v-if="m.usage.estimated">（估算）</template>
                <template v-if="m.cum_tokens != null"> · 累计 {{ fmtTok(m.cum_tokens) }} token</template>
              </summary>
              <div class="cost-body">
                <div class="cost-row"><span>本次输入</span><b>{{ fmtTok(m.usage.prompt_tokens || 0) }} token</b></div>
                <div class="cost-row"><span>本次输出</span><b>{{ fmtTok(m.usage.completion_tokens || 0) }} token</b></div>
                <div class="cost-row"><span>数据来源</span><b>{{ m.usage.estimated ? '本地估算（模型未返回 usage）' : '模型返回的 usage' }}</b></div>
                <div v-if="ctxInfo && ctxInfo.budget && ctxInfo.budget.limit" class="cost-row">
                  <span>会话预算</span>
                  <b>{{ fmtTok(ctxInfo.budget.used) }} / {{ fmtTok(ctxInfo.budget.limit) }} token（{{ ctxInfo.budget.percent }}%·估算）</b>
                </div>
              </div>
            </details>
          </div>
          </template>
        </div>

        <div v-if="workflowRun && workflowRun.status === 'active'" class="workflow-banner">
          <AppIcon name="workflow" :stroke-width="1.9" />
          <span>工作流「{{ workflowRun.workflow_name || '' }}」：第 {{ workflowRun.step_index + 1 }} / {{ workflowRun.total }} 步<template v-if="wfCurrentStep"> · {{ wfCurrentStep }}</template></span>
          <button class="btn sm primary" :disabled="streaming" @click="autoRunWorkflow">继续运行</button>
          <button class="link-btn" :disabled="streaming" @click="cancelWorkflowRun">取消</button>
        </div>

        <div v-if="error" class="error-bar">{{ error }}</div>

        <!-- 单步超时：暂停并询问 继续等待 / 跳过 / 中止 -->
        <div v-if="slowPrompts.length" class="slow-panel" role="alertdialog" aria-live="assertive">
          <div v-for="s in slowPrompts" :key="s.id" class="slow-item">
            <span class="slow-ico"><AppIcon name="alert" :stroke-width="2" /></span>
            <div class="slow-main">
              <div class="slow-title">
                这一步比预期慢（已 {{ Math.round((s.elapsed_ms || 0) / 1000) }}s）· {{ toolLabel(s.name) }}
                <span class="slow-hint">已暂停等待你的选择</span>
              </div>
              <div class="slow-sub">继续等待、跳过这一步（让 Agent 换方案），或中止整个任务？</div>
            </div>
            <div class="slow-actions">
              <button class="btn sm" @click="resolveSlow(s, 'continue')">继续等待</button>
              <button class="btn sm" @click="resolveSlow(s, 'skip')">跳过</button>
              <button class="btn sm danger" @click="resolveSlow(s, 'abort')">中止</button>
            </div>
          </div>
        </div>
      </div>

      <div class="to-bottom-wrap">
        <transition name="fade-up">
          <button v-if="!atBottom && messages.length" class="to-bottom" title="回到底部" @click="jumpToBottom">
            <AppIcon name="arrowDown" :stroke-width="2" />
            <span>回到最新</span>
          </button>
        </transition>
      </div>

      <div class="composer">
        <!-- 计划执行中：已完成步数 / 当前步骤 / 已用时间 / 预计耗时（估算） -->
        <div v-if="planInfo" class="plan-live">
          <span class="pp-dot"></span>
          <span class="pp-main">
            计划执行中 · 已完成 <b>{{ planInfo.done }}/{{ planInfo.total }}</b>
            <template v-if="planInfo.current"> · 当前：{{ planInfo.current }}</template>
          </span>
          <span class="pp-time">已用 {{ fmtElapsed(planInfo.elapsed) }}<template v-if="planInfo.est"> · 预计 {{ planInfo.est.text }}<em class="est-tag">估算</em></template></span>
        </div>

        <!-- 上下文余量进度条（常驻一行，可点击展开明细） -->
        <div v-if="showContext && ctxInfo" class="ctx-wrap">
          <div
            class="ctx-bar"
            :class="ctxLevel"
            role="button"
            tabindex="0"
            :aria-expanded="ctxDetailOpen ? 'true' : 'false'"
            :title="ctxBarTitle"
            aria-label="上下文用量，点击查看明细"
            @click="toggleCtxDetail"
            @keydown.enter.prevent="toggleCtxDetail"
          >
            <span class="ctx-label">上下文</span>
            <div class="ctx-track" aria-hidden="true"><div class="ctx-fill" :style="{ width: ctxBarWidth }"></div></div>
            <span class="ctx-text">{{ ctxBarText }}</span>
            <AppIcon class="ctx-chev" :class="{ open: ctxDetailOpen }" name="chevronDown" :stroke-width="2" />
          </div>
          <div v-if="ctxInfo.low" class="ctx-low-hint">
            <AppIcon name="alert" :stroke-width="2" />
            <span>上下文即将用尽，建议新开会话或压缩</span>
            <button class="link-btn" :disabled="compressing || streaming" @click="compressNow">立即压缩</button>
            <button class="link-btn" :disabled="streaming" @click="newSession">新开会话</button>
          </div>
          <div v-if="ctxDetailOpen" class="ctx-detail">
            <div class="ctx-detail-head">
              <span class="ctx-detail-title">上下文明细</span>
              <span class="ctx-detail-actions">
                <button class="btn sm" :disabled="compressing || streaming" @click="compressNow">
                  {{ compressing ? '压缩中…' : '立即压缩' }}
                </button>
                <button class="icon-btn always" title="收起" @click="ctxDetailOpen = false">
                  <AppIcon name="close" :stroke-width="2" />
                </button>
              </span>
            </div>
            <div class="ctx-breakdown">
              <div class="ctx-part">
                <div class="ctx-part-head"><span>系统提示</span><b>{{ fmtTok(ctxInfo.breakdown.system) }}</b></div>
                <div class="ctx-part-track"><i :style="{ width: partWidth(ctxInfo.breakdown.system) }"></i></div>
              </div>
              <div class="ctx-part">
                <div class="ctx-part-head"><span>早期摘要</span><b>{{ fmtTok(ctxInfo.breakdown.summary || 0) }}</b></div>
                <div class="ctx-part-track"><i :style="{ width: partWidth(ctxInfo.breakdown.summary || 0) }"></i></div>
              </div>
              <div class="ctx-part">
                <div class="ctx-part-head"><span>近期对话</span><b>{{ fmtTok(ctxInfo.breakdown.history) }}</b></div>
                <div class="ctx-part-track"><i :style="{ width: partWidth(ctxInfo.breakdown.history) }"></i></div>
              </div>
              <div class="ctx-part">
                <div class="ctx-part-head"><span>当前输入</span><b>{{ fmtTok(inputTokens) }}</b></div>
                <div class="ctx-part-track"><i :style="{ width: partWidth(inputTokens) }"></i></div>
              </div>
            </div>
            <div class="ctx-detail-note">{{ ctxDetailNote }}</div>
            <div v-if="ctxInfo.compactions && ctxInfo.compactions.length" class="ctx-comp-list">
              <button class="link-btn" @click="openCompression({ events: ctxInfo.compactions })">
                查看最近 {{ ctxInfo.compactions.length }} 条压缩记录（可回看原文）
              </button>
            </div>
          </div>
        </div>

        <div class="composer-box">
          <textarea
            ref="inputEl"
            v-model="input"
            rows="1"
            :placeholder="streaming ? '正在生成，可点击右侧按钮停止' : '输入消息，Enter 发送，Shift+Enter 换行'"
            @input="autoGrow"
            @keydown.enter.exact.prevent="send"
          ></textarea>
          <button
            v-if="streaming"
            class="send-btn stop"
            :class="{ stopping }"
            :disabled="stopping"
            title="停止生成"
            @click="stop"
          >
            <AppIcon name="stop" :stroke-width="2" />
          </button>
          <button v-else class="send-btn" :disabled="!input.trim()" title="发送" @click="send">
            <AppIcon name="send" :stroke-width="2" />
          </button>
        </div>

        <!-- 输入框下方：复杂度提示 + 消耗统计（小字，可点开看明细） -->
        <div v-if="(showComplexity && lastComplexity) || showCost" class="composer-meta">
          <span v-if="showComplexity && lastComplexity" class="cmp-chip" :class="lastComplexity.level" :title="complexityReason">
            <span class="cmp-dot"></span>{{ lastComplexity.summary }}
          </span>
          <span v-else-if="showComplexity" class="cmp-chip idle" title="按规则估算，不额外调用模型">复杂度：发送后判断</span>
          <span v-if="showComplexity && showCost" class="meta-sep" aria-hidden="true">·</span>
          <button v-if="showCost" class="cost-chip" title="点击在任务面板查看消耗与预算明细" @click="openCostPanel">
            累计 {{ fmtTok(usageTotal) }} token（估算）<template v-if="budget.limit"> · 预算 {{ fmtTok(budget.limit) }}（{{ budget.percent }}%）</template>
          </button>
          <span v-if="showCost && budget.warn" class="budget-warn">
            <AppIcon name="alert" :stroke-width="2" /> 预算已用 {{ budget.percent }}%
          </span>
          <span v-if="showCost && usageSpike" class="budget-warn">
            <AppIcon name="alert" :stroke-width="2" /> 近 5 分钟消耗偏快（{{ fmtTok(ratePerMin) }} token/分钟）
          </span>
        </div>
        <div class="composer-hint">内容由模型生成，请核实重要信息 · 写操作会先确认 · 数据仅保存在本机</div>
      </div>

      <!-- 任务面板：目标 / 计划 / 产物 / 改动 / 步骤 / 摘要 -->
      <transition name="task-drawer">
        <aside v-if="taskOpen" class="task-drawer" :style="{ width: taskWidth + 'px' }">
          <ResizeHandle
            side="right"
            :width="taskWidth"
            :min="300"
            :max="taskMaxWidth"
            :default-width="340"
            label="任务面板宽度"
            @update:width="setTaskWidth"
            @dragend="saveTaskWidth"
            @reset="resetTaskWidth"
          />
          <div class="task-head">
            <span class="task-head-title">任务面板</span>
            <button class="icon-btn always" title="收起" @click="taskOpen = false">
              <AppIcon name="close" :stroke-width="2" />
            </button>
          </div>
          <div class="task-body">
            <div v-if="memLoading && !memory" class="empty-tip">加载中…</div>
            <template v-else-if="memory">
              <section class="task-sec">
                <h4>任务目标</h4>
                <div class="task-goal">{{ memory.goal || '尚未设定目标（制定计划或调用 task_memory 时自动记录）' }}</div>
              </section>

              <section v-if="showCost && ctxInfo" class="task-sec">
                <h4>消耗与预算 <span class="task-count">token 为估算，usage 优先</span></h4>
                <div class="task-budget-row">
                  <label>会话预算（token，0 = 不限制）</label>
                  <div class="task-budget-ctrl">
                    <input v-model.number="budgetInput" type="number" min="0" step="1000" class="approval-input budget-input" />
                    <button class="btn sm" :disabled="budgetSaving" @click="saveBudget">{{ budgetSaving ? '保存中…' : '保存' }}</button>
                  </div>
                </div>
                <div v-if="budget.limit" class="budget-mini">
                  <div class="budget-track"><div class="budget-fill" :class="{ warn: budget.percent >= 80, over: budget.exceeded }" :style="{ width: Math.min(100, budget.percent) + '%' }"></div></div>
                  <span>{{ fmtTok(budget.used) }} / {{ fmtTok(budget.limit) }}（{{ budget.percent }}%·估算）</span>
                </div>
                <div class="task-kv"><span>累计消耗</span><b>{{ fmtTok(usageTotal) }} token{{ ctxInfo.usage.calls ? ` · ${ctxInfo.usage.calls} 次模型调用` : '' }}</b></div>
                <div class="task-kv"><span>输入 / 输出</span><b>{{ fmtTok(ctxInfo.usage.prompt_tokens) }} / {{ fmtTok(ctxInfo.usage.completion_tokens) }} token</b></div>
                <div class="task-kv"><span>最近 5 分钟消耗速率</span><b>{{ fmtTok(ratePerMin) }} token/分钟（估算）</b></div>
                <div v-if="usageSpike" class="usage-spike">消耗速度异常飙升：最近 5 分钟明显高于会话平均（估算），请留意预算。</div>
                <div v-if="budget.limit && budget.warn" class="usage-warn">预算已用 {{ budget.percent }}%（估算），即将达到上限。</div>
                <div v-if="budget.exceeded" class="usage-warn">预算已用尽，下一次发送前会暂停并询问。</div>
              </section>

              <section v-if="showContext && ctxInfo" class="task-sec">
                <h4>压缩记录 <span class="task-count">{{ (ctxInfo.compactions || []).length }}</span></h4>
                <div v-if="!(ctxInfo.compactions || []).length" class="empty-tip">尚未压缩过；历史超过预算或达到阈值时会自动压缩，也可在输入框上方点「立即压缩」。</div>
                <div v-for="c in (ctxInfo.compactions || []).slice(0, 8)" :key="c.id" class="comp-item">
                  <div class="comp-line">
                    <span class="res-chip">{{ c.kind === 'turns' ? '对话摘要' : '工具输出归档' }}</span>
                    <template v-if="c.kind === 'turns'">压缩 {{ c.count }} 条早期消息，节省约 {{ fmtTok(c.tokens_saved) }} token（估算）</template>
                    <template v-else>归档 {{ c.count }} 条旧消息里的工具输出（原文可回看）</template>
                  </div>
                  <div v-if="c.summary" class="comp-sum">{{ c.summary }}</div>
                  <div v-if="c.archives && c.archives.length" class="comp-archives">
                    <button v-for="a in c.archives.slice(0, 3)" :key="a.id" class="link-btn" @click="openArchive(a)">
                      查看原文 · {{ a.label || a.tool }}（{{ a.chars }} 字）
                    </button>
                  </div>
                </div>
              </section>

              <section v-if="ctxInfo && (ctxInfo.remembered_approvals || []).length" class="task-sec">
                <h4>已记住的批准 <span class="task-count">仅本会话</span></h4>
                <div class="task-detail">本会话内以下低风险操作不再询问：{{ ctxInfo.remembered_approvals.map(rememberLabel).join('、') }}</div>
                <button class="link-btn danger-link" @click="clearRemembered">清除记住的批准</button>
              </section>

              <section v-if="memory.plan" class="task-sec">
                <h4>计划进度 <span class="task-count">{{ planDone }}/{{ memory.plan.steps.length }}</span></h4>
                <ol class="task-plan">
                  <li v-for="(s, i) in memory.plan.steps" :key="i" :class="s.status">
                    <span class="task-plan-dot"></span>
                    <em>{{ s.text }}</em>
                  </li>
                </ol>
              </section>

              <section class="task-sec">
                <h4>产物 <span class="task-count">{{ (memory.artifacts_list || []).length }}</span></h4>
                <div v-if="!(memory.artifacts_list || []).length" class="empty-tip">还没有产物</div>
                <div v-for="a in memory.artifacts_list" :key="a.id" class="task-art" @click="openPreview(a)">
                  <span class="task-art-ico"><AppIcon :name="artifactIcon(a.kind)" :stroke-width="1.8" /></span>
                  <div class="task-art-main">
                    <div class="task-art-name">{{ a.title || a.name }}</div>
                    <div class="task-art-path">{{ a.path }}</div>
                  </div>
                  <AppIcon name="eye" class="task-art-eye" :stroke-width="1.9" />
                </div>
              </section>

              <section class="task-sec">
                <h4>
                  文件改动 <span class="task-count">{{ activeChanges.length }}</span>
                  <button v-if="activeChanges.length" class="link-btn danger-link" @click="undoSession">全部撤销</button>
                </h4>
                <div v-if="!memory.changes.length" class="empty-tip">暂无文件改动</div>
                <div v-for="c in memory.changes.slice(0, 14)" :key="c.id" class="task-change" :class="{ undone: c.rolled_back }">
                  <div class="task-change-main">
                    <span class="task-change-kind">{{ changeKind(c.kind) }}</span>
                    <span class="task-change-path" :title="c.path">{{ c.path }}{{ c.new_path ? ' → ' + c.new_path : '' }}</span>
                  </div>
                  <button v-if="!c.rolled_back" class="link-btn" @click="undoChange(c.id)">撤销</button>
                  <span v-else class="task-undone">已撤销</span>
                </div>
              </section>

              <section class="task-sec">
                <h4>最近步骤 <span class="task-count">{{ memory.steps.length }}</span></h4>
                <div v-if="!memory.steps.length" class="empty-tip">暂无记录</div>
                <div v-for="(s, i) in memory.steps.slice(-12).reverse()" :key="i" class="task-step">
                  <span class="task-step-tool">{{ s.tool }}</span>
                  <span class="task-step-text">{{ s.summary }}</span>
                </div>
              </section>

              <section v-if="memory.summary" class="task-sec">
                <h4>上下文摘要 <span class="task-count">自动压缩</span></h4>
                <div class="task-summary">{{ memory.summary }}</div>
              </section>
            </template>
            <div v-else class="empty-tip">选择或开始一个会话后可查看任务状态。</div>
          </div>
        </aside>
      </transition>
    </section>

    <PreviewDrawer :artifact="previewArtifact" @close="previewArtifact = null" @deleted="onArtifactDeleted" />

    <!-- 保存为工作流 -->
    <teleport to="body">
      <div v-if="wfModal" class="modal-mask" @click.self="closeWorkflowModal">
        <div class="modal-card wf-modal-card">
          <div class="modal-head">
            <h3>保存为工作流</h3>
            <button class="icon-btn always" @click="closeWorkflowModal"><AppIcon name="close" :stroke-width="2" /></button>
          </div>
          <p class="modal-sub">
            把这次流程固化下来，之后可一键重跑。每个非空行是一步；想做成可配置项就写
            <code>{参数名}</code>，还可写成 <code>{参数名=默认值}</code>，运行时填写后自动替换。
          </p>
          <div class="wf-draft-row">
            <button class="btn sm primary" :disabled="wfBuilding" @click="buildWorkflowWithAI">
              <AppIcon name="brain" :stroke-width="1.9" /> {{ wfBuilding ? '正在循环构建…' : 'AI 构建工作流' }}
            </button>
            <button class="btn sm" :disabled="wfBuilding || wfDrafting" @click="draftWorkflowFromChat">
              <AppIcon name="workflow" :stroke-width="1.9" /> {{ wfDrafting ? '正在整理流程…' : '快速草稿' }}
            </button>
            <span class="wf-draft-hint">AI 构建会先梳理任务与关键步骤，再循环「思考 → 调工具 → 校验 → 修正」，必要时新建技能再拼成工作流。</span>
          </div>
          <div v-if="wfBuildLog.length || wfBuilding" class="wf-build">
            <div class="wf-build-head">
              <span class="wf-build-dot" :class="{ live: wfBuilding }"></span>
              <span class="wf-build-phase">{{ wfBuildPhase || (wfBuilding ? '构建中…' : '构建完成') }}</span>
              <button v-if="wfBuilding" class="btn sm" @click="stopBuild">停止</button>
            </div>
            <div ref="buildLogEl" class="wf-build-log">
              <div v-for="(it, i) in wfBuildLog" :key="i" :class="['wf-log-item', it.kind]">
                <span class="wf-log-tag">{{ it.tag }}</span>
                <span class="wf-log-text">{{ it.text }}</span>
              </div>
            </div>
            <div v-if="wfPendingSkills.length" class="wf-pending">
              待入库的新技能（保存工作流时一并保存）：
              <span v-for="s in wfPendingSkills" :key="s.slug" class="res-chip">
                {{ s.name }} · {{ s.kind === 'code' ? '可执行 skill_' + s.slug : '提示词' }}
              </span>
            </div>
          </div>
          <label class="modal-field">名称<input v-model="wfForm.name" placeholder="例如：销售数据区域汇总报告" /></label>
          <label class="modal-field">说明<input v-model="wfForm.description" placeholder="可选，一句话说明这个流程做什么" /></label>
          <label class="modal-field">步骤（每行一步）<textarea v-model="wfForm.steps" rows="7" spellcheck="false"></textarea></label>
          <div v-if="wfParams.length" class="modal-params">
            识别到的参数：<span v-for="p in wfParams" :key="p" class="res-chip">{{ p }}</span>
          </div>
          <div v-if="wfError" class="notice error">{{ wfError }}</div>
          <div class="modal-foot">
            <button class="btn" @click="closeWorkflowModal">取消</button>
            <button class="btn primary" :disabled="wfSaving" @click="saveWorkflow">{{ wfSaving ? '保存中…' : '保存工作流' }}</button>
          </div>
        </div>
      </div>
    </teleport>

    <!-- 预算用尽：暂停并询问是否继续 -->
    <teleport to="body">
      <div v-if="budgetAsk" class="modal-mask budget-mask" @click.self="cancelBudgetAsk">
        <div class="modal-card budget-card" role="alertdialog" aria-modal="true">
          <div class="modal-head">
            <h3><AppIcon name="alert" :stroke-width="2" /> 会话预算已用尽，已暂停</h3>
            <button class="icon-btn always" title="关闭" @click="cancelBudgetAsk"><AppIcon name="close" :stroke-width="2" /></button>
          </div>
          <p class="modal-sub">
            本次会话已消耗约 <b>{{ fmtTok(budget.used) }}</b> token，达到预算上限 <b>{{ fmtTok(budget.limit) }}</b>（token 为估算，usage 优先）。是否继续本次对话？
          </p>
          <div class="budget-ask-raise">
            <label>把预算改为</label>
            <input v-model.number="budgetAsk.raise" type="number" min="0" step="1000" class="approval-input budget-input" />
            <button class="btn sm" :disabled="budgetSaving" @click="raiseBudgetAndContinue">保存新预算并继续</button>
          </div>
          <div class="modal-foot">
            <button class="btn" @click="cancelBudgetAsk">停止</button>
            <button class="btn primary" @click="continueWithBudget">继续本次（不修改预算）</button>
          </div>
        </div>
      </div>
    </teleport>

    <!-- 压缩详情：压缩了什么、原文在哪 -->
    <teleport to="body">
      <div v-if="compressionModal" class="modal-mask" @click.self="compressionModal = null">
        <div class="modal-card comp-modal">
          <div class="modal-head">
            <h3>压缩记录</h3>
            <button class="icon-btn always" @click="compressionModal = null"><AppIcon name="close" :stroke-width="2" /></button>
          </div>
          <p class="modal-sub">
            系统只把「最近几轮之外」的早期对话合并成结构化摘要（模型生成，保留目标/结论/文件路径/未完成事项），并归档旧消息里的工具输出原文；系统提示、最近几轮对话、工作记忆不会被压掉。只有摘要会减少模型上下文，节省数为本地估算；工具输出归档只减小本地存储，可随时回看原文。
          </p>
          <div v-if="compressionEvents.length === 0" class="empty-tip">这次没有可展示的压缩记录。</div>
          <div v-for="(ev, i) in compressionEvents" :key="i" class="comp-modal-item">
            <div class="comp-line">
              <span class="res-chip">{{ ev.kind === 'turns' ? '早期对话摘要' : '工具输出归档' }}</span>
              <template v-if="ev.kind === 'turns'">压缩了 {{ ev.count }} 条早期消息，约从 {{ fmtTok(ev.tokens_before) }} 降到 {{ fmtTok(ev.tokens_after) }} token，节省约 {{ fmtTok(ev.tokens_saved) }} token（估算）</template>
              <template v-else>归档了 {{ ev.count }} 条旧消息里的工具输出（原文已存本地，可回看；不影响模型上下文）</template>
            </div>
            <div v-if="ev.kind === 'turns' && ev.summary" class="comp-sum-modal">{{ ev.summary }}</div>
            <div v-if="ev.kind === 'turns' && ev.summary" class="comp-sum-copy">
              <CopyButton :text="ev.summary" label="复制摘要" variant="ghost" />
            </div>
            <div v-if="ev.archives && ev.archives.length" class="comp-archives">
              <span class="comp-archive-label">原文已存本地：</span>
              <button v-for="a in ev.archives" :key="a.id" class="link-btn" @click="openArchive(a)">
                {{ a.label || a.tool }}（{{ a.chars }} 字）· 查看原文
              </button>
            </div>
          </div>
        </div>
      </div>
    </teleport>

    <!-- 原文存档查看 -->
    <teleport to="body">
      <div v-if="archiveModal" class="modal-mask" @click.self="archiveModal = null">
        <div class="modal-card archive-modal">
          <div class="modal-head">
            <h3>{{ archiveModal.label || '原文存档' }}<span v-if="archiveModal.chars" class="modal-count">{{ archiveModal.chars }} 字</span></h3>
            <button class="icon-btn always" @click="archiveModal = null"><AppIcon name="close" :stroke-width="2" /></button>
          </div>
          <div class="archive-body">
            <div v-if="archiveModal.loading" class="empty-tip">加载原文中…</div>
            <pre v-else class="archive-pre">{{ archiveModal.content }}</pre>
          </div>
          <div class="modal-foot">
            <span class="config-meta">原文保存在本机数据库，仅用于回看；已压缩的内容不会重新进入模型上下文。</span>
            <CopyButton v-if="!archiveModal.loading && archiveModal.content" :text="archiveModal.content" label="复制原文" variant="chip" />
            <button class="btn" @click="archiveModal = null">关闭</button>
          </div>
        </div>
      </div>
    </teleport>

    <transition name="toast">
      <div v-if="toast" class="chat-toast">{{ toast }}</div>
    </transition>
  </div>
</template>

<script setup>
import { ref, reactive, computed, onMounted, nextTick, onBeforeUnmount, watch } from 'vue'
import { useRoute } from 'vue-router'
import { marked } from 'marked'
import DOMPurify from 'dompurify'
import hljs from 'highlight.js/lib/common'
import { api, streamChat, streamPost } from '../api/client'
import AppIcon from '../components/AppIcon.vue'
import BrandMark from '../components/BrandMark.vue'
import CopyButton from '../components/CopyButton.vue'
import ToolResult from '../components/ToolResult.vue'
import PreviewDrawer from '../components/PreviewDrawer.vue'
import ResizeHandle from '../components/ResizeHandle.vue'
import { copyText } from '../utils/clipboard'
import { confirmDialog } from '../utils/confirm'
import { usePanelWidth } from '../utils/layoutPrefs'
import { toolIcon, artifactIcon } from '../utils/icons'

const route = useRoute()

const TOOL_LABELS = {
  fs_list: '列目录', fs_read: '读取文件', fs_write: '写文件', fs_delete: '删除文件', fs_move: '移动文件', fs_search: '搜索文件',
  shell_exec: '命令执行', browser_open: '浏览器 · 打开', browser_click: '浏览器 · 点击', browser_type: '浏览器 · 填写',
  browser_screenshot: '浏览器 · 截图', browser_extract: '浏览器 · 提取', create_artifact: '生成交付物',
  plan_task: '制定计划', update_plan: '更新计划', remember: '记住偏好', recall: '回忆', task_memory: '工作记忆', kb_search: '知识库检索',
  web_search: '联网搜索', calculator: '计算器', python_exec: '代码执行', http_request: 'HTTP 请求'
}
const PENDING_LABELS = {
  fs_list: '读取目录', fs_read: '读取中', fs_write: '写入中', fs_delete: '删除中', fs_move: '移动中', fs_search: '搜索中',
  shell_exec: '执行中', browser_open: '打开中', browser_click: '点击中', browser_type: '填写中', browser_screenshot: '截图中', browser_extract: '提取中', create_artifact: '生成中', plan_task: '提交计划', update_plan: '更新计划',
  remember: '保存中', recall: '检索中', task_memory: '记录中', kb_search: '检索中',
  web_search: '搜索中', calculator: '计算中', python_exec: '运行中', http_request: '请求中'
}
const CHANGE_KIND = { write: '覆盖', create: '新建', delete: '删除', delete_dir: '删目录', move: '移动', artifact: '产物', append: '追加' }
const REMEMBER_LABELS = {
  'fs_write:create': '新建文件',
  'fs_write:append': '追加写入文件',
  'create_artifact:create': '生成新交付物'
}
function rememberLabel(k) {
  return REMEMBER_LABELS[k] || k
}

const suggestions = [
  '读工作区里的 sales.xlsx，按区域汇总，生成一份带图表的 pptx 放到工作区',
  '看看工作区里有什么文件，挑一个总结一下',
  '帮我查一下今天的科技热点，整理成一段简报',
  '把工作区里的文档加入知识库，然后总结一下重点'
]

const sessions = ref([])
const currentId = ref('')
const messages = ref([])
const input = ref('')
const streaming = ref(false)
const stopping = ref(false)
const creating = ref(false)
const error = ref('')
const scroller = ref(null)
const inputEl = ref(null)
const copied = ref('')
const atBottom = ref(true)
const now = ref(Date.now())

const previewArtifact = ref(null)
const taskOpen = ref(false)

/* 面板宽度可自由拖动调节，按面板分别记住上次宽度 */
function taskMaxWidth() {
  return Math.min(760, Math.max(360, Math.round(window.innerWidth * 0.62)))
}
const {
  width: sessionWidth,
  setWidth: setSessionWidth,
  save: saveSessionWidth,
  reset: resetSessionWidth
} = usePanelWidth('chat-sessions', { fallback: 248, min: 180, max: 420 })
const {
  width: taskWidth,
  setWidth: setTaskWidth,
  save: saveTaskWidth,
  reset: resetTaskWidth
} = usePanelWidth('chat-task', { fallback: 340, min: 300, max: taskMaxWidth })
const memory = ref(null)
const memLoading = ref(false)
const workflowRun = ref(null)
// 工作流因预算暂停：记录暂停时的步骤，用户补完预算继续这条消息后，从下一步自动接着跑
const wfPaused = ref(null) // { runId, idx, text, sid }
const toast = ref('')
const wfModal = ref(false)
const wfSaving = ref(false)
const wfDrafting = ref(false)
const wfError = ref('')
const wfForm = reactive({ name: '', description: '', steps: '' })
// AI 循环构建工作流：流式日志、待入库技能、每步引用的技能/工具
const wfBuilding = ref(false)
const wfBuildLog = ref([])
const wfBuildPhase = ref('')
const wfPendingSkills = ref([])
const wfStepsMeta = ref([])
const wfBuildController = ref(null)
const buildLogEl = ref(null)

const wfCurrentStep = computed(() => {
  const r = workflowRun.value
  if (!r) return ''
  const prompt = (r.prompts || [])[r.step_index] || ''
  const m = prompt.match(/本步任务：(.+)/)
  const text = (m ? m[1] : prompt).replace(/\s+/g, ' ').trim()
  if (!text) return ''
  return text.length > 24 ? text.slice(0, 24) + '…' : text
})

/* ---------------- 上下文 / 成本 / 复杂度治理状态 ---------------- */
const ctxInfo = ref(null) // 后端 /sessions/{id}/context 快照
const ctxDetailOpen = ref(false)
const compressing = ref(false)
const lastComplexity = ref(null) // { level, label, summary, est_steps, reasons, basis }
const slowPrompts = ref([]) // 单步超时等待用户选择：继续等待 / 跳过 / 中止
const budgetInput = ref(0)
const budgetSaving = ref(false)
const budgetAsk = ref(null) // { text, raise, sid }
const compressionModal = ref(null)
const archiveModal = ref(null)
const sessionQuery = ref('')
const renamingId = ref('')
const renameText = ref('')
const hasMoreMessages = ref(false)
const loadingMore = ref(false)
const MSG_PAGE = 200
const filteredSessions = computed(() => {
  const q = sessionQuery.value.trim().toLowerCase()
  if (!q) return sessions.value
  return sessions.value.filter((s) => String(s.title || '').toLowerCase().includes(q))
})
const userOverflow = reactive({}) // 用户消息是否超过 2 行
const expandedUsers = reactive(new Set()) // 已展开的用户消息

let copyTimer = null
let tickTimer = null
let stopFallback = null
let controller = null
let clockTimer = null
let ignoreScrollUntil = 0
let keySeq = 0
let toastTimer = null

function nextKey() {
  keySeq += 1
  return `m-${keySeq}`
}

function showToast(text) {
  toast.value = text
  clearTimeout(toastTimer)
  toastTimer = setTimeout(() => {
    toast.value = ''
  }, 2600)
}

/* ---------------- Markdown + 代码高亮 ---------------- */

function escapeHtml(s) {
  return String(s)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
}

const COPY_SVG = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="8.4" y="8.2" width="11.4" height="12.2" rx="2.8"/><path d="M15.6 8.2 V6.8 A2.5 2.5 0 0 0 13.1 4.3 H7.1 A2.5 2.5 0 0 0 4.6 6.8 V14.8 A2.5 2.5 0 0 0 7.1 17.3 H8.4"/></svg>'
const CHECK_SVG = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5.2 12.6 L10 17.3 L18.9 7.3"/></svg>'

marked.use({
  gfm: true,
  breaks: true,
  renderer: {
    code({ text, lang }) {
      const raw = (lang || '').trim().split(/\s+/)[0].toLowerCase()
      let label = raw || 'text'
      let body = ''
      try {
        if (raw && hljs.getLanguage(raw)) {
          body = hljs.highlight(text, { language: raw, ignoreIllegals: true }).value
        } else {
          const auto = hljs.highlightAuto(text)
          body = auto.value
          label = raw || auto.language || 'text'
        }
      } catch (e) {
        body = escapeHtml(text)
      }
      const encoded = encodeURIComponent(text)
      return (
        '<div class="code-block">' +
        '<div class="code-head">' +
        `<span class="code-lang">${escapeHtml(label)}</span>` +
        `<button type="button" class="code-copy" data-code="${encoded}" title="复制这段代码">${COPY_SVG}<span>复制</span></button>` +
        '</div>' +
        `<pre><code class="hljs">${body}</code></pre>` +
        '</div>'
      )
    }
  }
})

function renderMd(text) {
  if (!text) return ''
  let html = ''
  try {
    html = marked.parse(text)
  } catch (e) {
    html = escapeHtml(text).replace(/\n/g, '<br>')
  }
  return DOMPurify.sanitize(String(html), { ADD_ATTR: ['data-code'] })
}

async function writeClipboard(text) {
  return copyText(text)
}

function onMdClick(e) {
  const copyBtn = e.target.closest && e.target.closest('.code-copy')
  if (copyBtn) {
    const code = decodeURIComponent(copyBtn.dataset.code || '')
    writeClipboard(code).then((ok) => {
      if (!ok) return
      copyBtn.innerHTML = `${CHECK_SVG}<span>已复制</span>`
      copyBtn.classList.add('done')
      clearTimeout(copyBtn._t)
      copyBtn._t = setTimeout(() => {
        copyBtn.innerHTML = `${COPY_SVG}<span>复制</span>`
        copyBtn.classList.remove('done')
      }, 1500)
    })
    return
  }
  const a = e.target.closest && e.target.closest('a')
  if (!a) return
  const href = a.getAttribute('href') || ''
  if (!/^https?:\/\//i.test(href)) return
  e.preventDefault()
  if (window.agentRuntime && window.agentRuntime.openExternal) {
    window.agentRuntime.openExternal(href)
  } else {
    window.open(href, '_blank', 'noopener')
  }
}

/* ---------------- 展示辅助 ---------------- */

function parseEnv(text) {
  if (typeof text !== 'string' || !text.trim().startsWith('{')) return null
  try {
    const obj = JSON.parse(text)
    if (obj && typeof obj === 'object' && 'ok' in obj && 'summary' in obj) return obj
  } catch (e) {
    /* not an envelope */
  }
  return null
}

function hydrateMessage(m) {
  return {
    ...m,
    _k: m.id != null ? `m-${m.id}` : nextKey(),
    thinking: false,
    toolCalls: (m.tool_calls || []).map((t) => ({
      ...t,
      pending: false,
      env: parseEnv(t.output),
      approval: null
    }))
  }
}

const currentTitle = computed(() => {
  const hit = sessions.value.find((s) => s.id === currentId.value)
  return (hit && hit.title) || '新对话'
})

const topStatus = computed(() => {
  if (!streaming.value) return '会话仅保存在本机'
  const last = messages.value[messages.value.length - 1]
  if (!last || last.role !== 'assistant') return 'Agent 正在处理…'
  if (last.thinking) return thinkLabel(last)
  const pending = (last.toolCalls || []).find((c) => c.pending)
  if (pending) return pending.approval && pending.approval.decision == null ? `等待确认 · ${toolLabel(pending.name)}` : `${toolLabel(pending.name)} · ${pendingText(pending)}`
  return '正在输出回答…'
})

function toolLabel(name) {
  return TOOL_LABELS[name] || name
}
function pendingText(tc) {
  if (tc.approval && tc.approval.decision == null) return '等待确认'
  if (tc.approval && tc.approval.decision === 'approved') return '执行中'
  return PENDING_LABELS[tc.name] || '执行中'
}
function shortArgs(args) {
  let text = ''
  if (args && typeof args === 'object') {
    if (args.step_index != null) text = `第 ${args.step_index} 步 · ${args.status || ''}`
    else if (args.action) text = [args.action, args.url || args.selector || args.text || ''].filter(Boolean).join(' ')
    else if (args.path) text = args.path
    else if (args.command) text = args.command
    else if (args.query) text = args.query
    else if (args.expression) text = args.expression
    else if (args.url) text = args.url
    else if (args.goal) text = args.goal
    else if (args.content) text = args.content.replace(/\s+/g, ' ')
    else text = JSON.stringify(args)
  } else {
    text = String(args ?? '')
  }
  return text.length > 64 ? text.slice(0, 64) + '…' : text
}
function toolBrief(tc) {
  if (tc.env && tc.env.summary) return tc.env.summary
  if (tc.name === 'python_exec') return (tc.args.code || '').split('\n')[0].slice(0, 64)
  return shortArgs(tc.args)
}
function isFailed(tc) {
  return !!(tc.error || (tc.env && tc.env.ok === false))
}
function stateClass(tc) {
  if (tc.error) return 'ico-alert'
  const code = tc.env && tc.env.ok === false ? tc.env.code : ''
  if (['approval_denied', 'plan_rejected', 'danger_rejected'].includes(code)) return 'ico-alert'
  if (code === 'interrupted') return 'ico-muted'
  if (tc.env && tc.env.ok === false) return 'ico-alert'
  return 'ico-check'
}
function stateText(tc) {
  if (tc.error) return '失败'
  const code = tc.env && tc.env.ok === false ? tc.env.code : ''
  if (['approval_denied', 'plan_rejected', 'danger_rejected'].includes(code)) return '已拒绝'
  if (code === 'interrupted') return '已中断'
  if (tc.env && tc.env.ok === false) return '失败'
  return '完成'
}
function quickPreview(tc) {
  const d = tc.env && tc.env.ok ? tc.env.data : null
  if (!d || !d.preview || !d.preview.id) return null
  return { ...d.preview, path: d.path || d.preview.path, size: d.size || d.preview.size, title: d.title || d.preview.title }
}
function approvalIcon(kind) {
  return { file_write: 'edit', file_delete: 'trash', file_move: 'move', shell: 'terminal', plan: 'plan' }[kind] || 'shield'
}
function diffLines(diff) {
  return String(diff || '')
    .split('\n')
    .map((text) => {
      let cls = 'ctx'
      if (text.startsWith('+++') || text.startsWith('---')) cls = 'meta'
      else if (text.startsWith('@@')) cls = 'hunk'
      else if (text.startsWith('+')) cls = 'add'
      else if (text.startsWith('-')) cls = 'del'
      return { text, cls }
    })
}
function formatSize(n) {
  if (n == null) return ''
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`
  return `${(n / 1024 / 1024).toFixed(1)} MB`
}
function formatDuration(ms) {
  if (ms == null) return ''
  if (ms < 1000) return `${ms}ms`
  return `${(ms / 1000).toFixed(1)}s`
}

/* ---------------- 用户消息折叠（按实际渲染 2 行判断，不按字数硬切） ---------------- */

function userClamped(m) {
  return !expandedUsers.has(m._k) && userOverflow[m._k] !== false
}
function toggleUser(m) {
  if (expandedUsers.has(m._k)) expandedUsers.delete(m._k)
  else expandedUsers.add(m._k)
  nextTick(measureUsers)
}
function measureUsers() {
  nextTick(() => {
    const root = scroller.value
    if (!root) return
    root.querySelectorAll('.msg.user .user-text').forEach((el) => {
      const key = el.dataset.ukey
      if (!key) return
      const expanded = expandedUsers.has(key)
      if (expanded) el.classList.add('clamped')
      const over = el.scrollHeight > el.clientHeight + 2
      if (expanded) el.classList.remove('clamped')
      if (userOverflow[key] !== over) userOverflow[key] = over
    })
  })
}

/* ---------------- 上下文 / 成本 / 复杂度展示 ---------------- */

function fmtTok(n) {
  n = Number(n) || 0
  if (n >= 1000) return `${(n / 1000).toFixed(1)}k`
  return String(Math.round(n))
}
function tokensOf(u) {
  if (!u) return 0
  return (Number(u.prompt_tokens) || 0) + (Number(u.completion_tokens) || 0)
}
function estimateTextTokens(text) {
  if (!text) return 0
  const s = String(text)
  let cjk = 0
  for (let i = 0; i < s.length; i++) {
    const c = s.charCodeAt(i)
    if ((c >= 0x3000 && c <= 0x303f) || (c >= 0x3040 && c <= 0x30ff) || (c >= 0x3400 && c <= 0x4dbf) || (c >= 0x4e00 && c <= 0x9fff) || (c >= 0xf900 && c <= 0xfaff) || (c >= 0xff00 && c <= 0xffef)) cjk += 1
  }
  return Math.max(1, Math.ceil(cjk * 0.7 + (s.length - cjk) / 4))
}
function fmtElapsed(sec) {
  sec = Math.max(0, Number(sec) || 0)
  if (sec < 60) return `${Math.round(sec)} 秒`
  const m = Math.floor(sec / 60)
  const s = Math.round(sec % 60)
  return s ? `${m} 分 ${s} 秒` : `${m} 分钟`
}

const inputTokens = computed(() => (input.value.trim() ? estimateTextTokens(input.value) : 0))
const ctxUsedLive = computed(() => {
  if (!ctxInfo.value) return 0
  return (Number(ctxInfo.value.used_base) || 0) + inputTokens.value
})
const ctxPct = computed(() => {
  if (!ctxInfo.value || !ctxInfo.value.window) return 0
  return Math.min(100, (ctxUsedLive.value / ctxInfo.value.window) * 100)
})
const ctxPctText = computed(() => (ctxPct.value < 10 ? ctxPct.value.toFixed(1) : String(Math.round(ctxPct.value))))
const ctxBarWidth = computed(() => `${Math.min(100, ctxPct.value)}%`)
const ctxLevel = computed(() => (ctxPct.value >= 95 ? 'danger' : ctxPct.value >= 80 ? 'warn' : 'ok'))
// 常态只显示百分比（完整数字与估算口径放 title / 明细面板）；达到警戒线才显示「已用 / 窗口 · 百分比」
const ctxBarText = computed(() => {
  const c = ctxInfo.value
  if (!c) return ''
  if (ctxLevel.value !== 'ok') return `${fmtTok(ctxUsedLive.value)} / ${fmtTok(c.window)} · ${ctxPctText.value}%`
  return `${ctxPctText.value}%`
})
const ctxEstTitle = computed(() => {
  const c = ctxInfo.value
  if (!c) return ''
  const parts = []
  if (c.window_estimated) parts.push(`窗口上限 ${fmtTok(c.window)} 按模型名匹配估算，可在「设置」手动填写真实值`)
  if (c.source !== 'usage') parts.push('token 用量按字符本地估算（模型尚未返回 usage）')
  else parts.push('token 用量参考最近一次模型返回的 usage')
  return parts.join('；')
})
const ctxBarTitle = computed(() => {
  const c = ctxInfo.value
  if (!c) return ''
  const base = `上下文占用约 ${fmtTok(ctxUsedLive.value)} / ${fmtTok(c.window)} token（${ctxPctText.value}%）`
  const extra = ctxEstTitle.value
  return `${base}；${extra}。点击查看明细`
})
// 明细面板底部统一成一句话：口径说明 · 窗口估算 · 阈值/历史预算 · 省 token 模式（阈值相同时合并，避免「80% 自动压缩，80% 变黄」）
const ctxDetailNote = computed(() => {
  const c = ctxInfo.value
  if (!c) return ''
  const parts = []
  if (c.breakdown_note) parts.push(c.breakdown_note)
  if (c.window_estimated) parts.push(`窗口 ${fmtTok(c.window)} 按模型名估算，可在「设置」修改`)
  const a = c.auto_compact_pct
  const w = c.warn_pct
  const d = c.danger_pct
  const cap = c.history_soft_cap
  const capTxt = cap ? `历史超过 ${fmtTok(cap)} token` : ''
  if (a === w) {
    parts.push(capTxt ? `达到 ${a}% 或${capTxt} 自动压缩并变黄，${d}% 变红` : `达到 ${a}% 自动压缩并变黄，${d}% 变红`)
  } else {
    parts.push(
      capTxt
        ? `达到 ${a}% 自动压缩，${w}% 变黄，${d}% 变红；${capTxt} 也会自动压缩`
        : `达到 ${a}% 自动压缩，${w}% 变黄，${d}% 变红`
    )
  }
  if (c.saver_mode) parts.push('已开启省 token 模式')
  return parts.join(' · ')
})
const showContext = computed(() => (ctxInfo.value && ctxInfo.value.show ? ctxInfo.value.show.context : true))
const showCost = computed(() => (ctxInfo.value && ctxInfo.value.show ? ctxInfo.value.show.cost : true))
const showComplexity = computed(() => (ctxInfo.value && ctxInfo.value.show ? ctxInfo.value.show.complexity : true))
const budget = computed(
  () => (ctxInfo.value && ctxInfo.value.budget) || { limit: 0, used: 0, percent: 0, warn: false, exceeded: false }
)
const usageTotal = computed(() => (ctxInfo.value && ctxInfo.value.usage ? ctxInfo.value.usage.total_tokens || 0 : 0))
const ratePerMin = computed(() => (ctxInfo.value && ctxInfo.value.usage ? ctxInfo.value.usage.rate_per_min || 0 : 0))
const usageSpike = computed(() => !!(ctxInfo.value && ctxInfo.value.usage && ctxInfo.value.usage.spike))
const complexityReason = computed(() => {
  const c = lastComplexity.value
  if (!c) return '规则判断，未额外调用模型'
  const reasons = (c.reasons || []).join('；')
  return `${reasons ? '依据：' + reasons + '。' : ''}规则判断，未额外调用模型`
})
const compressionEvents = computed(() => (compressionModal.value && compressionModal.value.events) || [])

function partWidth(tok) {
  const total = Math.max(1, ctxUsedLive.value)
  return `${Math.max(2, Math.min(100, Math.round(((Number(tok) || 0) / total) * 100)))}%`
}

const planInfo = computed(() => {
  const p = memory.value && memory.value.plan
  if (!p || p.status !== 'active') return null
  const done = p.steps.filter((s) => ['done', 'skipped', 'revised'].includes(s.status)).length
  const cur = p.steps.find((s) => s.status === 'doing') || p.steps.find((s) => s.status === 'pending')
  const created = p.created_at ? parseTime(p.created_at) : null
  let elapsed = Number(p.elapsed_seconds) || 0
  if (created) elapsed = Math.max(elapsed, Math.floor((now.value - created.getTime()) / 1000))
  return { done, total: p.steps.length, current: cur ? cur.text : '', elapsed, est: p.estimate || null }
})

function compressedText(p) {
  if (!p) return ''
  const parts = []
  if (p.count) parts.push(`已压缩 ${p.count} 条早期消息`)
  if (p.tool_count) parts.push(`归档 ${p.tool_count} 条工具输出`)
  const saved = p.saved_tokens ? `节省约 ${fmtTok(p.saved_tokens)} token（估算）` : ''
  const head = parts.join('，') || '已压缩早期内容'
  return saved ? `${head}，${saved}` : head
}

async function refreshContext() {
  if (!currentId.value) {
    ctxInfo.value = null
    return
  }
  const id = currentId.value
  try {
    const data = await api.get(`/sessions/${id}/context`)
    if (currentId.value !== id) return
    ctxInfo.value = data
    budgetInput.value = (data.budget && data.budget.limit) || 0
  } catch (e) {
    /* 指标加载失败不打断对话 */
  }
}

function toggleCtxDetail() {
  ctxDetailOpen.value = !ctxDetailOpen.value
  if (ctxDetailOpen.value) refreshContext()
}

async function compressNow() {
  if (!currentId.value || compressing.value || streaming.value) return
  compressing.value = true
  try {
    const res = await api.post(`/sessions/${currentId.value}/compress`, {})
    if (res.context) ctxInfo.value = res.context
    showToast(res.message || '已压缩')
    await loadMessages(currentId.value)
    await refreshContext()
    await loadMemory()
  } catch (e) {
    showToast(`压缩失败：${e.message || e}`)
  } finally {
    compressing.value = false
  }
}

async function saveBudget() {
  if (!currentId.value) return
  budgetSaving.value = true
  try {
    const limit = Math.max(0, Math.round(Number(budgetInput.value) || 0))
    const res = await api.put(`/sessions/${currentId.value}/budget`, { limit })
    if (ctxInfo.value) {
      ctxInfo.value = {
        ...ctxInfo.value,
        usage: res.usage || ctxInfo.value.usage,
        budget: { limit: res.limit, used: res.used, percent: res.percent, warn: res.warn, exceeded: res.exceeded }
      }
    }
    budgetInput.value = res.limit
    showToast(res.limit ? `会话预算已设为 ${fmtTok(res.limit)} token` : '已取消会话预算限制')
  } catch (e) {
    showToast(`保存失败：${e.message || e}`)
  } finally {
    budgetSaving.value = false
  }
}

async function clearRemembered() {
  if (!currentId.value) return
  try {
    await api.del(`/sessions/${currentId.value}/approval-memory`)
    await refreshContext()
    showToast('已清除本会话记住的批准')
  } catch (e) {
    showToast(`清除失败：${e.message || e}`)
  }
}

function openCostPanel() {
  taskOpen.value = true
  loadMemory()
  refreshContext()
}

function openCompression(payload) {
  const events = (payload && payload.events) || (payload && payload.compactions) || []
  compressionModal.value = { events: Array.isArray(events) ? events : [] }
}

async function openArchive(a) {
  if (!a || !a.id) return
  archiveModal.value = { loading: true, label: a.label || a.tool || '原文存档', chars: a.chars || 0, content: '' }
  try {
    const res = await api.get(`/archives/${a.id}`)
    archiveModal.value = { ...archiveModal.value, loading: false, chars: res.chars || archiveModal.value.chars, content: res.content || '（原文为空）' }
  } catch (e) {
    archiveModal.value = { ...archiveModal.value, loading: false, content: `加载失败：${e.message || e}` }
  }
}

async function resolveSlow(s, action) {
  slowPrompts.value = slowPrompts.value.filter((x) => x.id !== s.id)
  try {
    await api.post(`/sessions/${currentId.value}/slow`, { call_id: s.id, action })
  } catch (e) {
    showToast(`操作失败：${e.message || e}`)
  }
}

function cancelBudgetAsk() {
  const t = budgetAsk.value && budgetAsk.value.text
  budgetAsk.value = null
  if (t && !input.value.trim()) {
    input.value = t
    nextTick(autoGrow)
  }
}

async function continueWithBudget() {
  if (!budgetAsk.value) return
  if (budgetAsk.value.sid && budgetAsk.value.sid !== currentId.value) {
    budgetAsk.value = null
    showToast('这条暂停的提问属于另一个对话，已取消；请回到原对话继续')
    return
  }
  const text = budgetAsk.value.text
  budgetAsk.value = null
  if (input.value.trim() === text) {
    input.value = ''
    resetInputHeight()
  }
  const ok = await sendPrompt(text, { forceBudget: true })
  await resumeWorkflowAfterPause(text, ok)
}

function takeBudgetAskText() {
  if (!budgetAsk.value) return ''
  const text = budgetAsk.value.text
  budgetAsk.value = null
  if (input.value.trim() === text) {
    input.value = ''
    resetInputHeight()
  }
  return text
}

async function raiseBudgetAndContinue() {
  if (!budgetAsk.value || !currentId.value) return
  if (budgetAsk.value.sid && budgetAsk.value.sid !== currentId.value) {
    budgetAsk.value = null
    showToast('这条暂停的提问属于另一个对话，已取消；请回到原对话继续')
    return
  }
  const text = budgetAsk.value.text
  const raise = Math.max(0, Math.round(Number(budgetAsk.value.raise) || 0))
  if (raise <= budget.value.used) {
    showToast('新预算需要大于已消耗的 token')
    return
  }
  budgetSaving.value = true
  try {
    const res = await api.put(`/sessions/${currentId.value}/budget`, { limit: raise })
    if (ctxInfo.value) {
      ctxInfo.value = {
        ...ctxInfo.value,
        usage: res.usage || ctxInfo.value.usage,
        budget: { limit: res.limit, used: res.used, percent: res.percent, warn: res.warn, exceeded: res.exceeded }
      }
    }
    budgetInput.value = res.limit
    takeBudgetAskText()
    showToast(`预算已提高到 ${fmtTok(res.limit)} token`)
    const ok = await sendPrompt(text, { forceBudget: true })
    await resumeWorkflowAfterPause(text, ok)
  } catch (e) {
    showToast(`保存失败：${e.message || e}`)
  } finally {
    budgetSaving.value = false
  }
}

function thinkLabel(m) {
  const t = (now.value - (m.phaseAt || m.startedAt || now.value)) / 1000
  if (m.phase === 'tool') return t < 2.2 ? '正在阅读工具结果…' : '正在整理思路…'
  if (m.phase === 'understand') return t < 2.4 ? '正在理解问题…' : '正在规划接下来的步骤…'
  return '正在组织回答…'
}
function thinkSecs(m) {
  if (!m.startedAt) return ''
  const sec = Math.max(0, (now.value - m.startedAt) / 1000)
  return sec < 0.6 ? '' : `${sec.toFixed(1)}s`
}

function metaLine(m) {
  const parts = []
  if (m.duration_ms != null) parts.push(`耗时 ${(m.duration_ms / 1000).toFixed(1)}s`)
  const steps = (m.toolCalls || []).length
  if (steps) parts.push(`${steps} 步工具`)
  if (m.stopped) parts.push('已停止')
  return parts.join(' · ')
}
function metaTitle(m) {
  if (!m.usage) return ''
  const p = m.usage.prompt_tokens || 0
  const c = m.usage.completion_tokens || 0
  return `输入 ${p.toLocaleString()} tokens / 输出 ${c.toLocaleString()} tokens`
}

function parseTime(iso) {
  if (!iso) return null
  const hasTz = /[zZ]$|[+-]\d\d:\d\d$/.test(iso)
  const d = new Date(hasTz ? iso : iso + 'Z')
  return Number.isNaN(d.getTime()) ? null : d
}
function formatTime(iso) {
  const d = parseTime(iso)
  if (!d) return ''
  const nowDate = new Date()
  const diff = (nowDate.getTime() - d.getTime()) / 1000
  if (diff < 60) return '刚刚'
  if (diff < 3600) return `${Math.floor(diff / 60)} 分钟前`
  if (d.toDateString() === nowDate.toDateString()) {
    return `${d.getHours()}:${String(d.getMinutes()).padStart(2, '0')}`
  }
  const y = new Date(nowDate.getTime() - 86400000)
  if (d.toDateString() === y.toDateString()) return '昨天'
  return `${d.getMonth() + 1}/${d.getDate()}`
}

/* ---------------- 滚动 ---------------- */

function onScroll() {
  if (Date.now() < ignoreScrollUntil) return
  const el = scroller.value
  if (!el) return
  atBottom.value = el.scrollHeight - el.scrollTop - el.clientHeight < 48
}
function scrollToBottom(force = false) {
  nextTick(() => {
    const el = scroller.value
    if (!el) return
    if (!force && !atBottom.value) return
    el.scrollTop = el.scrollHeight
    if (force) atBottom.value = true
  })
}
function smoothToBottom() {
  const el = scroller.value
  if (!el) return
  ignoreScrollUntil = Date.now() + 700
  atBottom.value = true
  el.scrollTo({ top: el.scrollHeight, behavior: 'smooth' })
}
function jumpToBottom() {
  smoothToBottom()
}

/* ---------------- 输入框 ---------------- */

function autoGrow() {
  const el = inputEl.value
  if (!el) return
  el.style.height = 'auto'
  el.style.height = Math.min(el.scrollHeight, 180) + 'px'
}
function resetInputHeight() {
  if (inputEl.value) inputEl.value.style.height = 'auto'
}
function useSuggestion(text) {
  input.value = text
  nextTick(() => {
    if (inputEl.value) {
      inputEl.value.focus()
      autoGrow()
    }
  })
}

/* ---------------- 消息操作 ---------------- */

function flashCopied(key) {
  copied.value = key
  clearTimeout(copyTimer)
  copyTimer = setTimeout(() => {
    copied.value = ''
  }, 1500)
}
async function copyRaw(m) {
  if (await writeClipboard(m.content)) flashCopied(m._k + ':raw')
}
function plainText(md) {
  const div = document.createElement('div')
  div.innerHTML = renderMd(md)
  return (div.textContent || '').trim()
}
async function copyPlain(m) {
  if (await writeClipboard(plainText(m.content))) flashCopied(m._k + ':plain')
}
async function copyUser(m) {
  if (await writeClipboard(String(m.content || ''))) flashCopied(m._k + ':u')
}
function insertQuote(text) {
  const excerpt = text.length > 90 ? text.slice(0, 90) + '…' : text
  const prefix = input.value && !input.value.endsWith('\n') ? input.value + '\n' : input.value
  input.value = `${prefix}> ${excerpt}\n`
  nextTick(() => {
    const el = inputEl.value
    if (!el) return
    el.focus()
    autoGrow()
    el.setSelectionRange(input.value.length, input.value.length)
  })
}
function quote(m) {
  insertQuote(plainText(m.content).replace(/\s+/g, ' ').trim())
}
/* 用户消息是纯文本，直接引用原文，不走 markdown 渲染 */
function quoteUser(m) {
  insertQuote(String(m.content || '').replace(/\s+/g, ' ').trim())
}

/* ---------------- 产物预览 / 撤销 ---------------- */

function openPreview(info) {
  if (!info || !info.id) return
  previewArtifact.value = { ...info }
}

function onArtifactDeleted() {
  showToast('产物已删除')
  refreshContext()
  if (taskOpen.value) loadMemory()
}

const rolledIds = computed(() => {
  const set = new Set()
  const changes = (memory.value && memory.value.changes) || []
  for (const c of changes) {
    if (c.rolled_back) set.add(c.id)
  }
  return set
})
const activeChanges = computed(() => ((memory.value && memory.value.changes) || []).filter((c) => !c.rolled_back))
const planDone = computed(() => {
  const p = memory.value && memory.value.plan
  if (!p) return 0
  return p.steps.filter((s) => ['done', 'skipped', 'revised'].includes(s.status)).length
})

function changeKind(kind) {
  return CHANGE_KIND[kind] || '写入'
}

async function loadMemory() {
  if (!currentId.value) {
    memory.value = null
    return
  }
  memLoading.value = true
  try {
    const data = await api.get(`/sessions/${currentId.value}/memory`)
    memory.value = data
    if (data.workflow_run) workflowRun.value = data.workflow_run
  } catch (e) {
    /* 任务面板加载失败不打断对话 */
  } finally {
    memLoading.value = false
  }
}

function toggleTaskPanel() {
  taskOpen.value = !taskOpen.value
  if (taskOpen.value) loadMemory()
}

async function undoChange(changeId) {
  error.value = ''
  try {
    await api.post(`/changes/${changeId}/rollback`, {})
    for (const m of messages.value) {
      for (const tc of m.toolCalls || []) {
        if (tc.env && tc.env.data && tc.env.data.change_id === changeId) tc.rolledBack = true
      }
    }
    if (memory.value && memory.value.changes) {
      const hit = memory.value.changes.find((c) => c.id === changeId)
      if (hit) hit.rolled_back = true
    }
    showToast('已撤销这次文件改动')
    await loadMemory()
  } catch (e) {
    error.value = e.message || String(e)
  }
}

async function undoSession() {
  if (!currentId.value) return
  const ok = await confirmDialog({
    title: '撤销本会话的文件改动',
    message: '确定撤销本次会话中所有尚未撤销的文件改动吗？\n被覆盖或删除的文件会恢复到改动前的内容。',
    confirmText: '全部撤销',
    danger: true
  })
  if (!ok) return
  error.value = ''
  try {
    const res = await api.post(`/sessions/${currentId.value}/rollback`, {})
    await loadMemory()
    showToast(res.count ? `已撤销 ${res.count} 处文件改动` : '没有需要撤销的改动')
    loadMessages(currentId.value)
  } catch (e) {
    error.value = e.message || String(e)
  }
}

/* ---------------- 审批 ---------------- */

function attachApproval(assistant, payload) {
  const tc = [...(assistant.toolCalls || [])].reverse().find((c) => c.pending && !c.approval)
  if (!tc) return
  const pl = payload.payload || {}
  const ap = { ...payload, decision: null, busy: false, error: '' }
  if (payload.kind === 'shell') {
    ap.editCommand = pl.command || ''
    ap.editCwd = pl.cwd || '.'
  } else if (payload.kind === 'plan') {
    ap.editGoal = pl.goal || ''
    const steps = Array.isArray(pl.steps) ? pl.steps : []
    const tools = Array.isArray(pl.step_tools) ? pl.step_tools : []
    // 兼容两种形态：步骤是字符串（+平行的 step_tools）或已经是 {text, tool} 对象
    ap.editSteps = steps.map((s, i) => {
      if (s && typeof s === 'object') return { text: String(s.text || ''), tool: String(s.tool || '') }
      return { text: String(s || ''), tool: String(tools[i] || '') }
    })
  }
  tc.approval = ap
}

async function decideApproval(tc, decision) {
  const ap = tc.approval
  if (!ap || ap.busy) return
  ap.busy = true
  ap.error = ''
  const approved = decision === 'approve' || decision === 'approve_remember'
  try {
    let edited = null
    if (approved) {
      if (ap.kind === 'shell') {
        edited = { command: String(ap.editCommand || '').trim(), cwd: String(ap.editCwd || '.').trim() || '.' }
      } else if (ap.kind === 'plan') {
        const steps = (ap.editSteps || [])
          .map((s) => {
            if (s && typeof s === 'object') return { text: String(s.text || '').trim(), tool: String(s.tool || '').trim() }
            return { text: String(s || '').trim(), tool: '' }
          })
          .filter((s) => s.text)
        if (!steps.length) {
          ap.error = '计划至少需要保留一个步骤'
          ap.busy = false
          return
        }
        edited = { goal: String(ap.editGoal || '').trim(), steps }
      }
    }
    if (decision === 'approve_remember' && !ap.payload.remember_key) {
      ap.error = '这类操作风险较高，不能记住，每次都需要确认'
      ap.busy = false
      return
    }
    await api.post(`/approvals/${ap.id}`, { decision, ...(edited ? { edited } : {}) })
    ap.decision = approved ? 'approved' : 'rejected'
    if (decision === 'approve_remember') ap.remembered = true
    if (decision === 'approve_remember') refreshContext()
  } catch (e) {
    ap.error = e.message || String(e)
  } finally {
    ap.busy = false
  }
}

function resumePlan() {
  if (streaming.value) return
  sendPrompt('请继续执行当前计划中尚未完成的步骤：先查看计划状态，从第一个未完成（待执行 / 进行中）的步骤接着做，不要重复已完成的步骤。')
}

/* ---------------- 工作流 ---------------- */

const wfParams = computed(() => {
  const found = new Set()
  const re = /\{([^\W\d]\w*)(?:=[^{}\n]*)?\}/gu
  let m
  while ((m = re.exec(wfForm.steps || ''))) found.add(m[1])
  return [...found]
})

function resetBuildState() {
  wfBuilding.value = false
  wfBuildLog.value = []
  wfBuildPhase.value = ''
  wfPendingSkills.value = []
  wfStepsMeta.value = []
  wfBuildController.value = null
}

function stopBuild() {
  const c = wfBuildController.value
  if (c) {
    try {
      c.abort()
    } catch (e) {
      /* ignore */
    }
  }
}

function closeWorkflowModal() {
  stopBuild()
  wfModal.value = false
}

function pushBuildLog(kind, tag, text) {
  if (!text) return
  wfBuildLog.value.push({ kind, tag, text })
  nextTick(() => {
    if (buildLogEl.value) buildLogEl.value.scrollTop = buildLogEl.value.scrollHeight
  })
}

function applyBuildResult(p) {
  if (!p || p.ok === false) return
  const d = p.draft || {}
  if (d.name) wfForm.name = d.name
  if (typeof d.description === 'string') wfForm.description = d.description
  const steps = Array.isArray(d.steps) ? d.steps : []
  if (steps.length) {
    wfForm.steps = steps.map((s) => s.text || '').filter(Boolean).join('\n')
    wfStepsMeta.value = steps.map((s) => ({ skill: s.skill || '', tools: s.tools || [] }))
  }
  if (Array.isArray(p.new_skills)) wfPendingSkills.value = p.new_skills
  const isModel = p.source === 'model'
  wfBuildPhase.value = isModel
    ? `构建完成：${steps.length} 步、${(d.params || []).length} 个参数、${p.rounds || 0} 轮校验修正`
    : '模型未配置或不可用，已按对话内容整理出基础草稿'
  pushBuildLog('phase', '完成', (p.summary ? p.summary + '；' : '') + '草稿已填入下方，检查后可保存')
  if (p.validation && p.validation.ok === false) {
    wfError.value = '草稿仍有未解决的问题：' + (p.validation.errors || []).join('；')
  }
  showToast(isModel ? '工作流草稿已生成，检查后可保存' : '模型暂时不可用，已按对话内容整理出草稿')
}

async function buildWorkflowWithAI() {
  if (!currentId.value || wfBuilding.value) return
  resetBuildState()
  wfBuilding.value = true
  wfError.value = ''
  wfBuildPhase.value = '准备构建…'
  const controller = new AbortController()
  wfBuildController.value = controller
  let finished = false
  try {
    await streamPost('/workflows/build', { session_id: currentId.value }, {
      onEvent(ev, p) {
        if (ev === 'phase') {
          wfBuildPhase.value = p.text || ''
          pushBuildLog('phase', '阶段', p.text || '')
        } else if (ev === 'thought') {
          pushBuildLog('think', '思考', p.text || '')
        } else if (ev === 'tool_call') {
          pushBuildLog('call', '调用', `${p.label || p.name}${p.summary ? '：' + p.summary : ''}`)
        } else if (ev === 'tool_result') {
          pushBuildLog(p.ok ? 'ok' : 'bad', p.ok ? '结果' : '失败', `${p.label || p.name}：${p.summary || ''}`)
        } else if (ev === 'staged_skill') {
          const s = p.skill || {}
          if (s.slug && !wfPendingSkills.value.some((x) => x.slug === s.slug)) wfPendingSkills.value.push(s)
          pushBuildLog('skill', '新技能', `${s.name}（${s.kind === 'code' ? '可执行 skill_' + s.slug : '提示词'}）`)
        } else if (ev === 'check') {
          const head = p.ok ? '校验通过' : `校验未通过（第 ${p.round || 1}/${p.max_rounds || 4} 轮）`
          pushBuildLog(p.ok ? 'ok' : 'bad', '校验', head + (p.ok ? '' : '：' + (p.errors || []).join('；')))
        } else if (ev === 'error') {
          wfError.value = p.message || '构建失败'
          pushBuildLog('bad', '错误', p.message || '构建失败')
        } else if (ev === 'done') {
          finished = true
          if (p.ok !== false) applyBuildResult(p)
        }
      }
    }, { signal: controller.signal })
    if (!finished) wfBuildPhase.value = '已停止'
  } catch (e) {
    if (e && e.name === 'AbortError') {
      wfBuildPhase.value = '已手动停止'
      pushBuildLog('phase', '停止', '已停止构建，已经生成的草稿与日志保留')
    } else {
      wfError.value = e.message || String(e)
    }
  } finally {
    wfBuilding.value = false
    wfBuildController.value = null
  }
}

function openWorkflowModal() {
  const lastUser = [...messages.value].reverse().find((m) => m.role === 'user')
  resetBuildState()
  wfForm.name = currentTitle.value === '新对话' ? '' : currentTitle.value
  wfForm.description = ''
  wfForm.steps = lastUser ? lastUser.content : ''
  wfError.value = ''
  wfDrafting.value = false
  wfModal.value = true
}

function openWorkflowFromMessage(m) {
  const prev = [...messages.value].slice(0, messages.value.indexOf(m)).reverse().find((x) => x.role === 'user')
  resetBuildState()
  wfForm.name = currentTitle.value === '新对话' ? '' : currentTitle.value
  wfForm.description = ''
  wfForm.steps = prev ? prev.content : ''
  wfError.value = ''
  wfDrafting.value = false
  wfModal.value = true
}

async function draftWorkflowFromChat() {
  if (!currentId.value || wfDrafting.value) return
  wfDrafting.value = true
  wfError.value = ''
  try {
    const d = await api.post('/workflows/draft', { session_id: currentId.value })
    if (d.name) wfForm.name = d.name
    if (d.description) wfForm.description = d.description
    if (Array.isArray(d.steps) && d.steps.length) wfForm.steps = d.steps.join('\n')
    wfStepsMeta.value = []
    showToast(d.source === 'model' ? '已根据对话生成流程草稿，检查后可保存' : '模型暂时不可用，已按对话内容整理出草稿')
  } catch (e) {
    wfError.value = e.message || String(e)
  } finally {
    wfDrafting.value = false
  }
}

async function saveWorkflow() {
  const steps = (wfForm.steps || '').split('\n').map((s) => s.trim()).filter(Boolean)
  if (!wfForm.name.trim()) {
    wfError.value = '请填写工作流名称'
    return
  }
  if (!steps.length) {
    wfError.value = '至少需要一个步骤'
    return
  }
  let stepsMeta = []
  let skillsUsed = []
  // 只有步骤行数和构建时一致，才把每步引用的技能/工具带进去（用户手动改过行数就按纯文本保存）
  if (wfStepsMeta.value.length === steps.length) {
    stepsMeta = steps.map((_, i) => {
      const m = wfStepsMeta.value[i] || {}
      return { skill: m.skill || '', tools: m.tools || [] }
    })
    skillsUsed = [...new Set(stepsMeta.map((m) => m.skill).filter(Boolean))]
  }
  const newSkills = wfPendingSkills.value.map((s) => ({
    name: s.name,
    slug: s.slug,
    description: s.description || '',
    kind: s.kind || 'prompt',
    prompt: s.prompt || '',
    code: s.code || '',
    params: s.params || [],
    tools: s.tools || [],
    enabled: true
  }))
  wfSaving.value = true
  wfError.value = ''
  try {
    const res = await api.post('/workflows', {
      name: wfForm.name.trim(),
      description: wfForm.description.trim(),
      params: wfParams.value,
      steps,
      tools: [],
      graph: {},
      steps_meta: stepsMeta,
      skills: skillsUsed,
      new_skills: newSkills
    })
    const savedN = (res && res.saved_skills && res.saved_skills.length) || 0
    resetBuildState()
    wfModal.value = false
    showToast(savedN ? `已保存到工作流，并入库 ${savedN} 个新技能` : '已保存到工作流，可在「工作流」页一键运行')
  } catch (e) {
    wfError.value = e.message || String(e)
  } finally {
    wfSaving.value = false
  }
}

async function wfAdvance(runId, idx) {
  const res = await api.post(`/workflow-runs/${runId}/advance`, { step_index: idx + 1 })
  return res.run
}

// 预算暂停后用户补完预算继续这条消息：确认跑完的是暂停的那一步，再推进到下一步并接着自动跑
async function resumeWorkflowAfterPause(text, ok) {
  const p = wfPaused.value
  if (!p || !ok) return
  wfPaused.value = null
  if (!currentId.value || p.sid !== currentId.value) return
  if (p.text !== text) return
  const run = workflowRun.value
  if (!run || run.id !== p.runId || run.status !== 'active') return
  try {
    workflowRun.value = await wfAdvance(run.id, p.idx)
  } catch (e) {
    error.value = e.message || String(e)
    return
  }
  await loadMemory()
  await autoRunWorkflow()
}

async function autoRunWorkflow() {
  if (!currentId.value || streaming.value) return
  let run = workflowRun.value
  if (!run || run.status !== 'active') {
    try {
      run = (await api.get(`/sessions/${currentId.value}/workflow-run`)).run
    } catch (e) {
      run = null
    }
    workflowRun.value = run
  }
  if (!run || run.status !== 'active') return
  while (run && run.status === 'active' && run.step_index < (run.prompts || []).length) {
    if (streaming.value) return
    const idx = run.step_index
    const ok = await sendPrompt(run.prompts[idx])
    // 没成功（预算暂停 / 出错 / 中止）时停在当前步，不要跳过，等用户处理后点「继续运行」
    if (!ok) {
      if (budgetAsk.value && budgetAsk.value.text === run.prompts[idx]) {
        wfPaused.value = { runId: run.id, idx, text: run.prompts[idx], sid: currentId.value }
        showToast(`工作流暂停在第 ${idx + 1} 步：补足预算继续这条消息后，会自动接着跑后面的步骤`)
      } else {
        showToast(`工作流停在第 ${idx + 1} 步，处理好上面的提示后点「继续运行」`)
      }
      break
    }
    const last = messages.value[messages.value.length - 1]
    if (last && last.role === 'assistant' && last.stopped) {
      showToast(`第 ${idx + 1} 步已被手动停止；点「继续运行」会重新执行这一步`)
      break
    }
    try {
      run = await wfAdvance(run.id, idx)
    } catch (e) {
      error.value = e.message || String(e)
      break
    }
    workflowRun.value = run
    await loadMemory()
    if (run && run.status === 'cancelled') break
  }
  if (run && run.status === 'done') {
    showToast(`工作流「${run.workflow_name || ''}」已全部完成`)
  } else {
    loadMemory()
  }
}

async function cancelWorkflowRun() {
  if (!workflowRun.value || streaming.value) return
  try {
    const res = await api.post(`/workflow-runs/${workflowRun.value.id}/cancel`, {})
    workflowRun.value = res.run
    wfPaused.value = null
    showToast('已取消工作流运行')
  } catch (e) {
    error.value = e.message || String(e)
  }
}

/* ---------------- 会话 ---------------- */

async function loadMessages(id, { keepMore = false } = {}) {
  const rows = await api.get(`/sessions/${id}/messages?limit=${MSG_PAGE}`)
  if (currentId.value !== id) return
  messages.value = rows.map(hydrateMessage)
  if (!keepMore) hasMoreMessages.value = rows.length >= MSG_PAGE
  atBottom.value = true
  scrollToBottom(true)
  nextTick(measureUsers)
}

async function loadEarlier() {
  if (!hasMoreMessages.value || loadingMore.value || !messages.value.length) return
  const first = messages.value.find((m) => m.id != null)
  if (!first) {
    hasMoreMessages.value = false
    return
  }
  const id = currentId.value
  loadingMore.value = true
  try {
    const rows = await api.get(`/sessions/${id}/messages?limit=${MSG_PAGE}&before=${first.id}`)
    if (currentId.value !== id) return
    if (!rows.length) {
      hasMoreMessages.value = false
      return
    }
    const el = scroller.value
    const prevHeight = el ? el.scrollHeight : 0
    const prevTop = el ? el.scrollTop : 0
    messages.value = [...rows.map(hydrateMessage), ...messages.value]
    hasMoreMessages.value = rows.length >= MSG_PAGE
    nextTick(() => {
      measureUsers()
      if (el) el.scrollTop = prevTop + (el.scrollHeight - prevHeight)
    })
  } catch (e) {
    showToast(`加载失败：${e.message || e}`)
  } finally {
    loadingMore.value = false
  }
}

async function loadSessions(selectFirst = true) {
  sessions.value = await api.get('/sessions')
  if (!currentId.value && sessions.value.length && selectFirst) {
    await selectSession(sessions.value[0].id)
  }
}

async function loadWorkflowState(id) {
  try {
    const res = await api.get(`/sessions/${id}/workflow-run`)
    workflowRun.value = res.run || null
  } catch (e) {
    workflowRun.value = null
  }
}

async function selectSession(id) {
  if (streaming.value) return
  currentId.value = id
  error.value = ''
  workflowRun.value = null
  wfPaused.value = null
  memory.value = null
  lastComplexity.value = null
  slowPrompts.value = []
  // 弹窗与暂停卡都属于具体会话，切换时一并清掉，避免把上一会话的提问发到当前会话
  budgetAsk.value = null
  compressionModal.value = null
  archiveModal.value = null
  hasMoreMessages.value = false
  loadingMore.value = false
  await loadMessages(id)
  await loadWorkflowState(id)
  await refreshContext()
  if (taskOpen.value) loadMemory()
}

async function newSession() {
  if (streaming.value) return
  creating.value = true
  try {
    const s = await api.post('/sessions', {})
    sessions.value.unshift(s)
    currentId.value = s.id
    messages.value = []
    error.value = ''
    workflowRun.value = null
    wfPaused.value = null
    memory.value = null
    ctxInfo.value = null
    lastComplexity.value = null
    slowPrompts.value = []
    budgetAsk.value = null
    compressionModal.value = null
    archiveModal.value = null
    hasMoreMessages.value = false
    atBottom.value = true
    nextTick(() => inputEl.value && inputEl.value.focus())
    await refreshContext()
  } catch (e) {
    error.value = e.message || String(e)
  } finally {
    creating.value = false
  }
}

function startRename(s) {
  if (renamingId.value) return
  renamingId.value = s.id
  renameText.value = s.title || ''
  nextTick(() => {
    const el = document.querySelector('.session-rename-input')
    if (el) {
      el.focus()
      el.select()
    }
  })
}

function cancelRename() {
  renamingId.value = ''
  renameText.value = ''
}

async function commitRename(s) {
  if (renamingId.value !== s.id) return
  const title = renameText.value.trim().slice(0, 80)
  renamingId.value = ''
  if (!title || title === s.title) return
  const prev = s.title
  s.title = title
  try {
    const updated = await api.patch(`/sessions/${s.id}`, { title })
    Object.assign(s, updated)
  } catch (e) {
    s.title = prev
    showToast(`重命名失败：${e.message || e}`)
  }
}

async function removeSession(s) {
  if (streaming.value) return
  const ok = await confirmDialog({
    title: '删除对话',
    message: `确定删除对话「${s.title}」？\n对话消息、任务记忆与压缩存档都会一并删除，无法恢复。`,
    confirmText: '删除',
    danger: true
  })
  if (!ok) return
  const id = s.id
  try {
    await api.del(`/sessions/${id}`)
  } catch (e) {
    error.value = e.message || String(e)
    return
  }
  sessions.value = sessions.value.filter((x) => x.id !== id)
  if (currentId.value === id) {
    currentId.value = ''
    messages.value = []
    memory.value = null
    ctxInfo.value = null
    workflowRun.value = null
    wfPaused.value = null
    budgetAsk.value = null
    compressionModal.value = null
    archiveModal.value = null
    hasMoreMessages.value = false
    if (sessions.value.length) await selectSession(sessions.value[0].id)
  }
}

/* ---------------- 计时器（思考状态条用） ---------------- */

function startTick() {
  stopTick()
  now.value = Date.now()
  tickTimer = setInterval(() => {
    now.value = Date.now()
  }, 100)
}
function stopTick() {
  if (tickTimer) {
    clearInterval(tickTimer)
    tickTimer = null
  }
}

/* ---------------- 发送 / 停止 ---------------- */

async function stop() {
  if (!streaming.value || stopping.value) return
  stopping.value = true
  try {
    await api.post(`/sessions/${currentId.value}/stop`, {})
  } catch (e) {
    error.value = e.message || String(e)
  }
  clearTimeout(stopFallback)
  stopFallback = setTimeout(() => {
    if (streaming.value && controller) controller.abort()
  }, 4000)
}

async function send() {
  const text = input.value.trim()
  if (!text || streaming.value) return
  input.value = ''
  resetInputHeight()
  await sendPrompt(text)
}

async function sendPrompt(text, opts = {}) {
  text = String(text || '').trim()
  if (!text || streaming.value) return false
  error.value = ''
  slowPrompts.value = []
  let pausedByBudget = false
  let pausedBudget = null
  const userMsg = { _k: nextKey(), role: 'user', content: text }
  const startedAt = Date.now()
  // 用 reactive 包一层：流式渐显每帧改 content 时才能触发视图更新（普通对象改属性不会触发）
  const assistant = reactive({
    _k: nextKey(),
    role: 'assistant',
    content: '',
    streaming: true,
    toolCalls: [],
    sources: [],
    compressed: null,
    thinking: true,
    phase: 'understand',
    phaseAt: startedAt,
    startedAt
  })

  /* ---- 流式渐显：模型输出按节奏逐步呈现，避免整段突然跳出 ---- */
  let donePayload = null
  const reveal = { raw: '', shown: 0, timer: null, done: false, settled: false, waiters: [], last: 0 }
  function syncReveal() {
    let next = reveal.shown
    if (next > 0 && next < reveal.raw.length) {
      const code = reveal.raw.charCodeAt(next - 1)
      if (code >= 0xd800 && code <= 0xdbff) next += 1
    }
    const text = reveal.raw.slice(0, next)
    if (assistant.content !== text) assistant.content = text
  }
  function settleReveal() {
    if (reveal.timer) {
      clearTimeout(reveal.timer)
      reveal.timer = null
    }
    reveal.shown = reveal.raw.length
    syncReveal()
    reveal.settled = true
    const waiters = reveal.waiters.splice(0)
    waiters.forEach((fn) => fn())
  }
  function pumpReveal() {
    reveal.timer = null
    const total = reveal.raw.length
    if (reveal.settled) return
    if (reveal.shown >= total) {
      if (reveal.done) settleReveal()
      return
    }
    const ts = performance.now()
    const dt = reveal.last ? Math.min(90, Math.max(16, ts - reveal.last)) : 32
    reveal.last = ts
    const backlog = total - reveal.shown
    // 基线约 60 字/秒（接近阅读节奏），积压越多越快，长回答不会拖太久；流结束后限速收尾（约 10 帧内补完）
    const cps = reveal.done ? 850 : 60 + Math.min(700, backlog * 1.6)
    let take = Math.max(1, Math.ceil((cps * dt) / 1000))
    if (reveal.done) take = Math.max(take, Math.ceil(backlog / 16))
    reveal.shown = Math.min(total, reveal.shown + take)
    syncReveal()
    if (atBottom.value) scrollToBottom()
    if (reveal.shown < total) reveal.timer = setTimeout(pumpReveal, 32)
    else if (reveal.done) settleReveal()
  }
  function kickReveal(delay = 16) {
    if (reveal.timer || reveal.settled) return
    reveal.timer = setTimeout(pumpReveal, delay)
  }
  function drainReveal() {
    reveal.done = true
    if (reveal.settled) return Promise.resolve()
    if (reveal.shown >= reveal.raw.length) {
      settleReveal()
      return Promise.resolve()
    }
    return new Promise((resolve) => {
      reveal.waiters.push(resolve)
      kickReveal(0)
    })
  }

  try {
    if (!currentId.value) {
      const s = await api.post('/sessions', {})
      sessions.value.unshift(s)
      currentId.value = s.id
    }
    streaming.value = true
    stopping.value = false

    messages.value.push(userMsg)
    messages.value.push(assistant)
    nextTick(measureUsers)
    atBottom.value = true
    scrollToBottom(true)
    startTick()
    controller = new AbortController()

    await streamChat(
      currentId.value,
      text,
      {
        onToken: (t) => {
          if (!t) return
          reveal.raw += t
          if (assistant.thinking) assistant.thinking = false
          kickReveal()
        },
        onEvent: (event, payload) => {
          if (event === 'tool_call') {
            assistant.thinking = false
            assistant.toolCalls.push({
              id: payload.id,
              name: payload.name,
              args: payload.args || {},
              output: '',
              env: null,
              pending: true,
              approval: null
            })
            scrollToBottom()
          } else if (event === 'approval') {
            attachApproval(assistant, payload)
            scrollToBottom()
          } else if (event === 'approval_resolved') {
            for (const tc of assistant.toolCalls) {
              if (tc.approval && tc.approval.id === payload.id && !tc.approval.decision) {
                tc.approval.decision = payload.decision === 'approve' ? 'approved' : 'rejected'
                tc.approval.busy = false
                if (payload.remembered) tc.approval.remembered = true
              }
            }
          } else if (event === 'approval_remembered') {
            refreshContext()
          } else if (event === 'tool_result') {
            const tc = assistant.toolCalls.find((c) => c.id === payload.id)
            if (tc) {
              tc.output = payload.output || ''
              tc.env = parseEnv(tc.output)
              tc.error = !!payload.error
              tc.duration_ms = payload.duration_ms
              tc.pending = false
            }
            if (!assistant.toolCalls.some((c) => c.pending)) {
              assistant.phase = 'tool'
              assistant.phaseAt = Date.now()
              assistant.thinking = true
            }
            scrollToBottom()
          } else if (event === 'sources') {
            assistant.sources = payload.sources || []
          } else if (event === 'compressed') {
            assistant.compressed = payload
          } else if (event === 'complexity') {
            lastComplexity.value = payload.complexity || null
            if (payload.complexity) assistant.complexity = payload.complexity
          } else if (event === 'step_slow') {
            if (!slowPrompts.value.some((s) => s.id === payload.id)) {
              slowPrompts.value.push({ ...payload, at: Date.now() })
            }
            scrollToBottom()
          } else if (event === 'step_slow_resolved') {
            slowPrompts.value = slowPrompts.value.filter((s) => s.id !== payload.id)
          } else if (event === 'usage') {
            if (payload.last) assistant.usage = payload.last
            if (payload.cum_tokens != null) assistant.cum_tokens = payload.cum_tokens
            if (ctxInfo.value) {
              ctxInfo.value = {
                ...ctxInfo.value,
                usage: payload.usage || ctxInfo.value.usage,
                budget: payload.budget || ctxInfo.value.budget
              }
            }
          } else if (event === 'budget_paused') {
            pausedByBudget = true
            pausedBudget = payload
          }
        },
        onError: (msg) => {
          error.value = msg
          assistant.streaming = false
          assistant.thinking = false
        },
        onDone: (payload) => {
          donePayload = payload || {}
          reveal.done = true
          kickReveal(0)
        }
      },
      { signal: controller.signal, forceBudget: !!opts.forceBudget }
    )
    // 等剩余文字渐显收尾后再结束「生成中」状态，避免内容突然整段跳出
    await drainReveal()
    const payload = donePayload || {}
    if (pausedByBudget || payload.budget_paused) {
      pausedByBudget = true
      const bp = (pausedBudget && pausedBudget.budget) || budget.value
      messages.value = messages.value.filter((m) => m._k !== assistant._k && m._k !== userMsg._k)
      const limit = Number(bp.limit) || 0
      const used = Number(bp.used) || Number(budget.value.used) || 0
      budgetAsk.value = { text, raise: Math.max(limit * 2, used + 1000, 1000), sid: currentId.value }
      input.value = text
      nextTick(() => {
        autoGrow()
        if (inputEl.value) inputEl.value.focus()
      })
      if (ctxInfo.value && pausedBudget) {
        ctxInfo.value = {
          ...ctxInfo.value,
          budget: pausedBudget.budget || ctxInfo.value.budget,
          usage: pausedBudget.usage || ctxInfo.value.usage
        }
      }
      return false
    }
    assistant.streaming = false
    assistant.thinking = false
    assistant.toolCalls.forEach((c) => {
      if (c.pending) {
        c.pending = false
        c.interrupted = true
      }
    })
    if (payload.message) {
      const msg = payload.message
      assistant.id = msg.id
      if (msg.duration_ms != null) assistant.duration_ms = msg.duration_ms
      if (msg.usage) assistant.usage = msg.usage
      assistant.stopped = !!msg.stopped
      if (msg.complexity) assistant.complexity = msg.complexity
      if (msg.cum_tokens != null) assistant.cum_tokens = msg.cum_tokens
      if (msg.sources && msg.sources.length) assistant.sources = msg.sources
      if (msg.compressed) assistant.compressed = msg.compressed
    } else if (payload.stopped) {
      assistant.stopped = true
    }
    slowPrompts.value = []
    nextTick(() => {
      if (atBottom.value) smoothToBottom()
    })
    api.get('/sessions').then((rows) => {
      sessions.value = rows
    })
    refreshContext()
    if (taskOpen.value) loadMemory()
    return true
  } catch (e) {
    if (e && (e.name === 'AbortError' || e.code === 20)) {
      assistant.streaming = false
      assistant.thinking = false
      assistant.stopped = true
      assistant.toolCalls.forEach((c) => {
        if (c.pending) {
          c.pending = false
          c.interrupted = true
        }
      })
    } else {
      error.value = e.message || String(e)
      assistant.streaming = false
      assistant.thinking = false
    }
    return false
  } finally {
    clearTimeout(stopFallback)
    stopFallback = null
    stopTick()
    // 异常 / 中止时把已收到的文字一次性补齐，避免停在半句
    reveal.done = true
    settleReveal()
    assistant.content = reveal.raw
    streaming.value = false
    stopping.value = false
    controller = null
    slowPrompts.value = []
    if (!pausedByBudget) {
      assistant.streaming = false
      assistant.thinking = false
    }
    scrollToBottom()
    nextTick(measureUsers)
    refreshContext()
    if (taskOpen.value) loadMemory()
  }
}

async function bootFromQuery(sid) {
  await loadSessions(false)
  if (sid) {
    await selectSession(sid)
    await autoRunWorkflow()
  } else if (!currentId.value && sessions.value.length) {
    await selectSession(sessions.value[0].id)
  }
}

onMounted(() => {
  clockTimer = setInterval(() => {
    now.value = Date.now()
  }, 1000)
  bootFromQuery(typeof route.query.sid === 'string' ? route.query.sid : '')
})

watch(
  () => route.query.sid,
  (sid) => {
    if (typeof sid === 'string' && sid && sid !== currentId.value && !streaming.value) {
      bootFromQuery(sid)
    }
  }
)

onBeforeUnmount(() => {
  clearTimeout(copyTimer)
  clearTimeout(stopFallback)
  clearTimeout(toastTimer)
  if (clockTimer) {
    clearInterval(clockTimer)
    clockTimer = null
  }
  stopTick()
  if (controller) controller.abort()
})
</script>
