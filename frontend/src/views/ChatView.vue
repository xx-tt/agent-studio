<template>
  <div
    class="chat-page"
    @dragenter="onDragEnter"
    @dragover="onDragOver"
    @dragleave="onDragLeave"
    @drop="onDrop"
  >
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
          <button class="btn sm" :class="{ active: filesOpen }" title="显示/收起上传文件与产物列表" @click="toggleFilesPanel">
            <AppIcon name="folder" :stroke-width="1.9" /> 文件
          </button>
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
              <div v-if="m.attachments && m.attachments.length" class="user-attach-line">
                <AppIcon name="file" :stroke-width="1.8" />
                <span
                  v-for="a in m.attachments"
                  :key="a.path"
                  class="user-attach-chip"
                  :title="a.path"
                >{{ a.name || a.path }}</span>
              </div>
              <div v-if="userPickChips(m).length" class="user-attach-line user-pick-line">
                <AppIcon name="tools" :stroke-width="1.8" />
                <span
                  v-for="p in userPickChips(m)"
                  :key="p.key"
                  class="user-attach-chip"
                >{{ p.kindLabel }}：{{ p.label }}</span>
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
                <!-- 模型思考中：轨道弧 + 菱形核心 + 轮播文案 + 计时 -->
                <div v-if="m.thinking" class="think-bar" :class="'phase-' + (m.step?.phase || m.phase)" aria-live="polite">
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
                  <span v-if="m.stepCount > 1" class="think-steps">{{ m.stepCount }} 步</span>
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
                  <button class="sources-toggle" @click="toggleSources(m._k)">
                    <AppIcon name="knowledge" :stroke-width="1.8" />
                    <span>参考来源 · {{ sourcesSummary(m.sources) }}</span>
                    <AppIcon name="chevronDown" class="sources-caret" :class="{ open: expandedSources.has(m._k) }" :stroke-width="1.8" />
                  </button>
                  <div v-if="expandedSources.has(m._k)" class="sources-list">
                    <div v-for="s in m.sources" :key="s.n" class="source-item">
                      <div class="source-head">
                        <span class="source-n">[{{ s.n }}]</span>
                        <span class="source-doc">{{ s.doc }}</span>
                        <span class="source-chunk">第 {{ s.chunk }} 段</span>
                        <span class="source-copy">
                          <CopyButton :text="s.text" variant="mini" title="复制该段来源" />
                        </span>
                        <button class="source-expand" @click="toggleSourceText(m._k + ':' + s.n)">
                          {{ expandedSourceTexts.has(m._k + ':' + s.n) ? '收起' : '展开全文' }}
                        </button>
                      </div>
                      <div class="source-text" :class="{ clamped: !expandedSourceTexts.has(m._k + ':' + s.n) }">{{ s.text }}</div>
                    </div>
                  </div>
                </div>

                <template v-for="g in toolGroups(m.toolCalls || [])" :key="g.key">
                  <!-- 连续多次过程类调用：合并为一行摘要，默认省略明细，点开才看 -->
                  <details v-if="g.items.length > 1" class="tool-card done quiet-group" :class="{ retry: g.retryCount > 0 }">
                    <summary class="tool-row">
                      <span class="tool-icon">
                        <AppIcon :name="toolIcon(g.items[0].name)" :stroke-width="1.8" />
                      </span>
                      <span class="tool-tag">{{ g.label }} ×{{ g.items.length }}</span>
                      <code class="tool-args">{{ g.brief }}</code>
                      <span class="tool-state" :class="{ pending: g.running }">
                        <AppIcon
                          v-if="!g.running"
                          class="state-ico"
                          :class="g.retryCount > 0 ? 'ico-warn' : 'ico-check'"
                          :name="g.retryCount > 0 ? 'alert' : 'check'"
                          :stroke-width="2"
                        />
                        {{ g.running ? '进行中…' : (g.retryCount > 0 ? `含 ${g.retryCount} 次重试` : '已完成') }}<template v-if="g.duration_ms != null"> · {{ formatDuration(g.duration_ms) }}</template>
                      </span>
                      <AppIcon class="tool-chevron" name="chevron" :stroke-width="2" />
                    </summary>
                    <div class="tool-detail quiet-list">
                      <details v-for="tc in g.items" :key="tc.id" class="quiet-item" :class="{ retry: isQuietFail(tc), error: isFailed(tc) && !isQuietFail(tc) }">
                        <summary class="tool-row">
                          <span class="tool-icon">
                            <AppIcon :name="toolIcon(tc.name)" :stroke-width="1.8" />
                          </span>
                          <span class="tool-tag">{{ toolLabel(tc.name) }}</span>
                          <code class="tool-args">{{ toolBrief(tc) }}</code>
                          <span class="tool-state">
                            {{ tc.pending ? pendingText(tc) : stateText(tc) }}<template v-if="tc.duration_ms != null"> · {{ formatDuration(tc.duration_ms) }}</template>
                          </span>
                          <AppIcon class="tool-chevron" name="chevron" :stroke-width="2" />
                        </summary>
                        <div v-if="!tc.pending" class="tool-detail">
                          <ToolResult
                            :tc="tc"
                            :rolled-ids="rolledIds"
                            @preview="openPreview"
                            @undo="undoChange"
                            @resume-plan="resumePlan"
                          />
                        </div>
                      </details>
                    </div>
                  </details>

                  <!-- 单个调用 / 产物与写入操作：保持原有展示 -->
                  <template v-else>
                    <template v-for="tc in g.items" :key="tc.id">
                    <!-- 执行中：图标 + 专属微动效 + 卡片扫光；权限请求统一贴在输入框上方 -->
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
                    </div>

                    <!-- 完成 / 失败：一行摘要，点开看结构化结果；产物卡片默认展开，排在回答文字下方 -->
                    <details
                      v-else
                      class="tool-card done"
                      :class="{ error: isFailed(tc) && !isQuietFail(tc), retry: isQuietFail(tc) }"
                      :data-tool="tc.name"
                      :open="!!tc.autoOpen"
                    >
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
                  </template>
                </template>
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

        <div v-if="questionDock" class="question-dock" :class="{ stacked: pendingApprovals.length > 0 }">
          <div class="qd-head">
            <span class="qd-badge">请确认 {{ questionDock.index + 1 }}/{{ questionDock.questions.length }}</span>
            <span class="qd-title">{{ questionDock.questions[questionDock.index].title }}</span>
          </div>
          <div class="qd-options">
            <button
              v-for="(opt, i) in questionDock.questions[questionDock.index].options"
              :key="i"
              class="qd-opt"
              :title="opt.label"
              @click="chooseOption(opt)"
            >{{ opt.short }}</button>
            <button class="qd-opt custom" @click="startCustomChoice">都不满意 · 自定义…</button>
          </div>
          <div v-if="questionDock.answers.length || questionDock.defaultChoice" class="qd-foot">
            <span v-if="questionDock.answers.length" class="qd-selected">
              已选：{{ questionDock.answers.map((a) => a.choice).join(' · ') }}
            </span>
            <button v-if="questionDock.defaultChoice" class="qd-default" @click="chooseDefault">
              按默认方案继续 →
            </button>
          </div>
        </div>

        <!-- 权限请求：贴在输入框上方；同意在左、拒绝在右 -->
        <div v-if="pendingApprovals.length" class="approval-dock" :class="{ stacked: !!questionDock }" role="alertdialog" aria-live="assertive">
          <div v-for="item in pendingApprovals" :key="item.tc.id || item.ap.id" class="approval-dock-item">
            <div
              v-if="item.ap.decision == null"
              class="approval-card compact in-dock"
              :class="{ 'is-risk': item.ap.kind === 'risk' || item.ap.payload.risk_info }"
            >
              <div class="approval-head">
                <span class="approval-ico"><AppIcon :name="approvalIcon(item.ap.kind)" :stroke-width="1.9" /></span>
                <div class="approval-titles">
                  <div v-if="riskKinds(item.ap).length" class="risk-tags">
                    <span class="risk-chip" :class="riskLevel(item.ap)">{{ riskLevel(item.ap) === 'high' ? '高风险' : '需注意' }}</span>
                    <span v-for="k in riskKinds(item.ap)" :key="k" class="risk-kind">{{ k }}</span>
                  </div>
                  <div class="approval-title">{{ item.ap.title }}</div>
                  <div class="approval-sub">{{ item.ap.summary }}</div>
                </div>
              </div>
              <input
                v-if="item.ap.kind === 'shell'"
                v-model="item.ap.editCommand"
                class="approval-input mono compact-cmd"
                spellcheck="false"
                aria-label="待执行命令（可修改）"
                title="执行前可修改命令"
              />
              <div v-else-if="approvalBrief(item.ap)" class="approval-brief">
                <AppIcon name="file" :stroke-width="1.8" />
                <span :title="approvalBrief(item.ap)">{{ approvalBrief(item.ap) }}</span>
              </div>
              <details v-if="item.ap.payload.diff || item.ap.kind === 'plan' || riskPreview(item.ap) || item.ap.payload.how" class="approval-more">
                <summary>查看详情</summary>
                <div v-if="item.ap.payload.diff" class="diff-view">
                  <div v-for="(line, i) in diffLines(item.ap.payload.diff)" :key="i" class="diff-line" :class="line.cls">{{ line.text || ' ' }}</div>
                </div>
                <div v-if="item.ap.kind === 'plan'" class="approval-plan-detail">
                  <div v-for="(s, i) in item.ap.editSteps" :key="i" class="approval-plan-step">{{ i + 1 }}. {{ s.text }}</div>
                </div>
                <div v-if="item.ap.payload.how" class="approval-how mono">{{ item.ap.payload.how }}</div>
                <div v-if="riskPreview(item.ap)" class="risk-preview">{{ riskPreview(item.ap) }}</div>
              </details>
              <div v-if="item.ap.error" class="approval-error">{{ item.ap.error }}</div>
              <div class="approval-actions">
                <button class="btn sm primary" :disabled="item.ap.busy" @click="decideApproval(item.tc, 'approve')">
                  {{ item.ap.busy ? '提交中…' : '同意' }}
                </button>
                <button class="btn sm" :disabled="item.ap.busy" @click="decideApproval(item.tc, 'reject')">拒绝</button>
              </div>
            </div>
            <div v-else class="approval-resolved in-dock" :class="item.ap.decision === 'rejected' ? 'rejected' : 'approved'">
              {{ item.ap.decision === 'rejected' ? '已拒绝该操作' : (item.ap.remembered ? '已同意并记住此类操作（本会话内不再询问）' : '已同意，正在执行…') }}
            </div>
          </div>
        </div>

        <div class="composer-box" :class="{ 'has-question-dock': !!questionDock || pendingApprovals.length > 0 }">
          <ComposerPlusMenu
            class="composer-plus"
            :picked="picks"
            :disabled="streaming"
            @pick="onPick"
            @file="openFilePicker"
            @screenshot="startScreenshot"
            @notify="showToast"
          />
          <div class="composer-input-wrap">
            <div v-if="picks.length" class="attach-list pick-list">
              <span
                v-for="p in picks"
                :key="p.key"
                class="pick-chip"
                :class="[p.kind, { pinned: p.pinned }]"
                :title="pickChipTitle(p)"
              >
                <AppIcon :name="pickKindIcon(p)" :stroke-width="1.8" />
                <span class="pick-chip-kind">{{ pickKindLabel(p.kind) }}</span>
                <span class="pick-chip-name">{{ p.label }}</span>
                <button
                  class="pick-pin"
                  :class="{ on: p.pinned }"
                  type="button"
                  :title="p.pinned ? '已固定：每轮自动带上 · 点击取消固定' : '仅本轮生效 · 点击固定为每轮自动带上'"
                  :aria-pressed="p.pinned ? 'true' : 'false'"
                  @click="togglePin(p)"
                >
                  <AppIcon name="pin" :stroke-width="1.9" />
                </button>
                <button class="attach-remove" type="button" title="移除" @click="removePick(p)">
                  <AppIcon name="close" :stroke-width="2" />
                </button>
              </span>
            </div>
            <div v-if="attachments.length" class="attach-list">
              <div
                v-for="a in attachments"
                :key="a.uid"
                class="attach-chip"
                :class="a.status"
                :title="a.status === 'error' ? a.error : (a.path || a.name)"
              >
                <AppIcon :name="a.image ? 'image' : 'file'" :stroke-width="1.8" />
                <span class="attach-name">{{ a.name }}</span>
                <span v-if="a.status === 'uploading'" class="attach-state">上传中…</span>
                <span v-else-if="a.status === 'error'" class="attach-state bad">失败</span>
                <span v-else-if="a.size" class="attach-size">{{ formatSize(a.size) }}</span>
                <button class="attach-remove" title="移除文件" @click="removeAttachment(a.uid)">
                  <AppIcon name="close" :stroke-width="2" />
                </button>
              </div>
            </div>
            <textarea
              ref="inputEl"
              v-model="input"
              rows="1"
              :placeholder="(questionDock && questionDock.customizing) ? '输入自定义回答，Enter 确认…' : (streaming ? '正在生成，可点击右侧按钮停止' : (attachments.length || picks.length ? '已选择文件或功能，补充说明或直接 Enter 发送' : '输入消息，Enter 发送，Shift+Enter 换行 · 可直接拖入文件'))"
              @input="autoGrow"
              @paste="onPaste"
              @keydown.enter.exact.prevent="send"
            ></textarea>
          </div>
          <input ref="fileInputEl" type="file" multiple class="hidden-file-input" @change="onPickFiles" />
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
          <button v-else class="send-btn" :disabled="!input.trim() && !attachments.length" title="发送" @click="send">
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

    <ResizeHandle
      v-if="filesOpen"
      side="right"
      :width="filesWidth"
      :min="220"
      :max="420"
      :default-width="270"
      label="文件区宽度"
      @update:width="setFilesWidth"
      @dragend="saveFilesWidth"
      @reset="resetFilesWidth"
    />
    <FilesPanel
      v-if="filesOpen"
      ref="filesPanelEl"
      :width="filesWidth"
      @close="filesOpen = false"
      @preview="openPreview"
      @changed="onFilesChanged"
    />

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

    <!-- 截屏：选择屏幕或窗口 -->
    <teleport to="body">
      <div v-if="shotPicker.open" class="modal-mask" @click.self="closeShotPicker">
        <div class="modal-card shot-modal">
          <div class="modal-head">
            <h3>选择要截取的区域</h3>
            <button class="icon-btn always" title="关闭" @click="closeShotPicker"><AppIcon name="close" :stroke-width="2" /></button>
          </div>
          <div class="shot-body">
            <div v-if="shotPicker.loading" class="empty-tip">正在获取屏幕画面…</div>
            <div v-else-if="!shotPicker.sources.length" class="empty-tip">没有可截取的屏幕或窗口（截屏需在桌面应用中使用）</div>
            <div v-else class="shot-grid">
              <button
                v-for="s in shotPicker.sources"
                :key="s.id"
                class="shot-item"
                type="button"
                :title="s.name"
                @click="chooseShot(s)"
              >
                <span class="shot-thumb"><img :src="s.thumbnail" :alt="s.name" /></span>
                <span class="shot-name">
                  <AppIcon :name="s.kind === 'screen' ? 'desktop' : 'appWindow'" :stroke-width="1.8" />
                  {{ s.name }}
                </span>
              </button>
            </div>
          </div>
          <div class="modal-foot">
            <span class="config-meta">选中的画面会作为图片附件贴到输入框，随消息一起发给模型看。</span>
            <button class="btn" @click="closeShotPicker">取消</button>
          </div>
        </div>
      </div>
    </teleport>

    <transition name="toast">
      <div v-if="fileDrag" class="file-drop-overlay">
        <div class="file-drop-box">
          <span class="file-drop-ico"><AppIcon name="file" :stroke-width="1.7" /></span>
          <div class="file-drop-title">松开即可上传到输入框</div>
          <div class="file-drop-sub">支持多个文件 · 单文件 ≤ 20MB · 自动写入工作区 uploads/ 目录</div>
        </div>
      </div>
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
import { api, streamChat, streamPost, uploadFile } from '../api/client'
import AppIcon from '../components/AppIcon.vue'
import BrandMark from '../components/BrandMark.vue'
import CopyButton from '../components/CopyButton.vue'
import ToolResult from '../components/ToolResult.vue'
import PreviewDrawer from '../components/PreviewDrawer.vue'
import FilesPanel from '../components/FilesPanel.vue'
import ResizeHandle from '../components/ResizeHandle.vue'
import ComposerPlusMenu from '../components/ComposerPlusMenu.vue'
import { copyText } from '../utils/clipboard'
import { confirmDialog } from '../utils/confirm'
import { usePanelWidth } from '../utils/layoutPrefs'
import { toolIcon, artifactIcon } from '../utils/icons'
import { parseQuestionOptions } from '../utils/questionOptions'
import { emitRefresh, uiAttachFile } from '../utils/setupBus'
import {
  sessions, currentId, creating, sessionQuery, renamingId, renameText,
  sessionStreaming, loadSessions, selectSession, newSession,
  startRename, cancelRename, commitRename, removeSession,
  onSessionSelect, onSessionCreate, onSessionRemove
} from '../utils/sessionStore'

const route = useRoute()

const TOOL_LABELS = {
  fs_list: '列目录', fs_read: '读取文件', fs_write: '写文件', fs_delete: '删除文件', fs_move: '移动文件', fs_search: '搜索文件',
  shell_exec: '命令执行', browser_open: '浏览器 · 打开', browser_click: '浏览器 · 点击', browser_type: '浏览器 · 填写',
  browser_screenshot: '浏览器 · 截图', browser_extract: '浏览器 · 提取', create_artifact: '生成交付物', docx_edit: '编辑 Word',
  plan_task: '制定计划', update_plan: '更新计划', remember: '记住偏好', recall: '回忆', task_memory: '工作记忆', kb_search: '知识库检索',
  web_search: '联网搜索', calculator: '计算器', python_exec: '代码执行', http_request: 'HTTP 请求'
}
const PENDING_LABELS = {
  fs_list: '读取目录', fs_read: '读取中', fs_write: '写入中', fs_delete: '删除中', fs_move: '移动中', fs_search: '搜索中',
  shell_exec: '执行中', browser_open: '打开中', browser_click: '点击中', browser_type: '填写中', browser_screenshot: '截图中', browser_extract: '提取中', create_artifact: '生成中', docx_edit: '编辑 Word 中', plan_task: '提交计划', update_plan: '更新计划',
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

const messages = ref([])
const input = ref('')
const attachments = ref([])
// 输入框左侧「+」主动选择的技能 / 工具 / 快捷控制：默认仅本轮生效，可点图钉固定为每轮自动带上
const picks = ref([])
const PICK_KIND_LABELS = { skill: '技能', tool: '工具', quick: '快捷' }
const shotPicker = reactive({ open: false, loading: false, sources: [] })
const fileDrag = ref(false)
const fileInputEl = ref(null)
const questionDock = ref(null)
// 权限请求统一提到输入框上方（按消息 / 工具调用顺序，最多同时一个待决策）
const pendingApprovals = computed(() => {
  const out = []
  for (const m of messages.value) {
    for (const tc of m.toolCalls || []) {
      if (tc.pending && tc.approval) out.push({ tc, ap: tc.approval })
    }
  }
  return out
})
function approvalBrief(ap) {
  const p = (ap && ap.payload) || {}
  if (p.src && p.dst) return `${p.src} → ${p.dst}`
  if (p.path) return p.size_before != null ? `${p.path}（${formatSize(p.size_before)} → ${formatSize(p.size_after)}）` : p.path
  if (p.url || p.host) return p.url || p.host
  if (p.how) return p.how
  return p.detail || p.note || ''
}
function riskInfo(ap) {
  const p = (ap && ap.payload) || {}
  return p.risk_info || (ap && ap.kind === 'risk' ? p : null)
}
function riskLevel(ap) {
  const info = riskInfo(ap)
  return info && info.level === 'high' ? 'high' : 'warn'
}
function riskKinds(ap) {
  const info = riskInfo(ap)
  return (info && info.kind_labels) || []
}
function riskPreview(ap) {
  const info = riskInfo(ap)
  return (info && info.preview) || ''
}
const expandedSources = ref(new Set())
const expandedSourceTexts = ref(new Set())
const streaming = ref(false)
const stopping = ref(false)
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
  width: taskWidth,
  setWidth: setTaskWidth,
  save: saveTaskWidth,
  reset: resetTaskWidth
} = usePanelWidth('chat-task', { fallback: 340, min: 300, max: taskMaxWidth })
const {
  width: filesWidth,
  setWidth: setFilesWidth,
  save: saveFilesWidth,
  reset: resetFilesWidth
} = usePanelWidth('chat-files', { fallback: 270, min: 220, max: 420 })
const filesPanelEl = ref(null)
const filesOpen = ref(true)
function toggleFilesPanel() {
  filesOpen.value = !filesOpen.value
  if (filesOpen.value) nextTick(() => filesPanelEl.value && filesPanelEl.value.refresh())
}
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
const hasMoreMessages = ref(false)
const loadingMore = ref(false)
const MSG_PAGE = 200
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
    else if (args.code) {
      const line = String(args.code).split('\n').map((s) => s.trim()).find((s) => s && !s.startsWith('#')) || ''
      text = line ? `Python：${line}` : '运行 Python 代码'
    }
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
  if (tc.name === 'python_exec') return shortArgs(tc.args)
  if (tc.env && tc.env.summary) return tc.env.summary
  return shortArgs(tc.args)
}

// 过程类工具默认省略明细：连续多次调用合并为一行摘要，让用户知道发生了什么、不刷屏
const QUIET_TOOLS = new Set(['python_exec', 'fs_read', 'fs_list', 'fs_search', 'calculator', 'kb_search', 'recall'])
function toolGroups(list) {
  const out = []
  let buf = []
  const flush = () => {
    if (!buf.length) return
    if (buf.length === 1) {
      out.push({ key: buf[0].id, items: buf })
    } else {
      const done = buf.filter((c) => !c.pending)
      const running = buf.some((c) => c.pending)
      const retryCount = buf.filter((c) => isQuietFail(c)).length
      const duration_ms = done.length ? done.reduce((s, c) => s + (c.duration_ms || 0), 0) : null
      const names = [...new Set(buf.map((c) => c.name))]
      const label = names.length === 1 ? toolLabel(names[0]) : '过程操作'
      const last = done[done.length - 1] || buf[buf.length - 1]
      out.push({
        key: buf[0].id,
        items: buf,
        label,
        brief: `已省略 ${buf.length - 1} 条明细 · ${toolBrief(last)}`,
        running,
        retryCount,
        duration_ms,
      })
    }
    buf = []
  }
  for (const tc of list || []) {
    if (QUIET_TOOLS.has(tc.name) && !(tc.approval && tc.approval.decision == null)) {
      buf.push(tc)
    } else {
      flush()
      out.push({ key: tc.id, items: [tc] })
    }
  }
  flush()
  return out
}
function isFailed(tc) {
  return !!(tc.error || (tc.env && tc.env.ok === false))
}
// 过程类工具（代码试探、读文件等）的中间失败不算报错，降级为「重试」温和提示
function isQuietFail(tc) {
  return QUIET_TOOLS.has(tc.name) && isFailed(tc)
}
function stateClass(tc) {
  const code = tc.env && tc.env.ok === false ? tc.env.code : ''
  if (['approval_denied', 'plan_rejected', 'danger_rejected'].includes(code) || tc.error) return 'ico-alert'
  if (code === 'interrupted') return 'ico-muted'
  if (isQuietFail(tc)) return 'ico-warn'
  if (tc.env && tc.env.ok === false) return 'ico-alert'
  return 'ico-check'
}
function stateText(tc) {
  const code = tc.env && tc.env.ok === false ? tc.env.code : ''
  if (['approval_denied', 'plan_rejected', 'danger_rejected'].includes(code)) return '已拒绝'
  if (code === 'interrupted') return '已中断'
  if (isQuietFail(tc)) return '未成功'
  if (tc.error || (tc.env && tc.env.ok === false)) return '失败'
  return '完成'
}
function quickPreview(tc) {
  const d = tc.env && tc.env.ok ? tc.env.data : null
  if (!d || !d.preview || !d.preview.id) return null
  return { ...d.preview, path: d.path || d.preview.path, size: d.size || d.preview.size, title: d.title || d.preview.title }
}
function approvalIcon(kind) {
  return { file_write: 'edit', file_delete: 'trash', file_move: 'move', shell: 'terminal', plan: 'plan', risk: 'shield' }[kind] || 'shield'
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
  if (m.step && m.step.label) return m.step.label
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
  if (!info || (!info.id && !info.file_path)) return
  previewArtifact.value = { ...info }
}

function onArtifactDeleted() {
  showToast('产物已删除')
  emitRefresh('files')
  refreshContext()
  if (taskOpen.value) loadMemory()
}

function onFilesChanged() {
  refreshContext()
  if (taskOpen.value) loadMemory()
}

// 文件侧栏「附到输入框」：直接复用已写入工作区的文件，不重复上传
watch(uiAttachFile, (req) => {
  if (!req || !req.path) return
  if (attachments.value.some((a) => a.path === req.path && a.status !== 'error')) {
    showToast('该文件已经在输入框里了')
    return
  }
  if (attachments.value.length >= MAX_ATTACH_COUNT) {
    showToast(`输入框最多添加 ${MAX_ATTACH_COUNT} 个文件`)
    return
  }
  attachments.value.push(reactive({
    uid: ++attachSeq,
    name: req.name || req.path.split('/').pop() || '文件',
    size: req.size || 0,
    image: /\.(png|jpe?g|gif|webp|bmp)$/i.test(req.name || ''),
    path: req.path,
    status: 'done',
    error: ''
  }))
  showToast(`已附到输入框：${req.name || req.path}`)
})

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

async function loadWorkflowState(id) {
  try {
    const res = await api.get(`/sessions/${id}/workflow-run`)
    workflowRun.value = res.run || null
  } catch (e) {
    workflowRun.value = null
  }
}

async function loadSession(id) {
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

function resetChatState() {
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
}

onSessionSelect((id) => {
  sessionStreaming.value = streaming.value
  if (!id) {
    resetChatState()
    return
  }
  return loadSession(id)
})
onSessionCreate(() => {
  resetChatState()
  nextTick(() => inputEl.value && inputEl.value.focus())
})
onSessionRemove((id) => {
  if (currentId.value === id) resetChatState()
})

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

function toggleSources(key) {
  const s = new Set(expandedSources.value)
  if (s.has(key)) s.delete(key)
  else s.add(key)
  expandedSources.value = s
}

function toggleSourceText(key) {
  const s = new Set(expandedSourceTexts.value)
  if (s.has(key)) s.delete(key)
  else s.add(key)
  expandedSourceTexts.value = s
}

function sourcesSummary(sources) {
  const list = sources || []
  const names = [...new Set(list.map((s) => s.doc).filter(Boolean))]
  const label = names.length === 1 ? names[0] : names.length ? `${names[0]} 等 ${names.length} 份文档` : `${list.length} 段`
  return `${label} · ${list.length} 段`
}

function chooseOption(opt) {
  const d = questionDock.value
  if (!d || d.busy || streaming.value) return
  const q = d.questions[d.index]
  if (!q) return
  d.answers.push({ question: q.title, choice: opt.label })
  d.customizing = false
  input.value = ''
  nextTick(autoGrow)
  advanceQuestions()
}

function startCustomChoice() {
  const d = questionDock.value
  if (!d || d.busy || streaming.value) return
  d.customizing = true
  nextTick(() => inputEl.value && inputEl.value.focus())
}

function chooseDefault() {
  const d = questionDock.value
  if (!d || d.busy || streaming.value) return
  const key = d.key
  const choice = d.defaultChoice || '默认方案'
  const target = messages.value.find((m) => m._k === key)
  if (target) target.answerChoices = [{ question: '按推荐默认方案', choice }]
  questionDock.value = null
  sendPrompt(`我已选择按默认方案继续：${choice}。请直接据此完成上面的任务并输出成品，不要再重复提问。`, { silentUser: true })
}

function advanceQuestions() {
  const d = questionDock.value
  if (!d) return
  if (d.index + 1 < d.questions.length) {
    d.index += 1
    return
  }
  const answers = d.answers.slice()
  const target = messages.value.find((m) => m._k === d.key)
  if (target) target.answerChoices = answers
  questionDock.value = null
  const lines = answers.map((a, i) => `${i + 1}. ${a.question} → ${a.choice}`).join('\n')
  sendPrompt(`我已按界面选项确认以下要求，请直接据此完成上面的任务并输出成品，不要再重复提问：\n${lines}`, { silentUser: true })
}

/* ---------------- 拖入 / 粘贴 / 选择文件 → 上传到输入框 ---------------- */

const MAX_UPLOAD_SIZE = 20 * 1024 * 1024
const MAX_ATTACH_COUNT = 10
let attachSeq = 0
let dragDepth = 0

function hasFiles(e) {
  const dt = e && e.dataTransfer
  return !!(dt && dt.types && Array.from(dt.types).includes('Files'))
}
function onDragEnter(e) {
  if (!hasFiles(e)) return
  e.preventDefault()
  dragDepth += 1
  fileDrag.value = true
}
function onDragOver(e) {
  if (!hasFiles(e)) return
  e.preventDefault()
  if (e.dataTransfer) e.dataTransfer.dropEffect = 'copy'
  fileDrag.value = true
}
function onDragLeave(e) {
  if (!hasFiles(e)) return
  dragDepth = Math.max(0, dragDepth - 1)
  if (dragDepth === 0) fileDrag.value = false
}
function onDrop(e) {
  if (!hasFiles(e)) return
  e.preventDefault()
  dragDepth = 0
  fileDrag.value = false
  if (e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files.length) addFiles(e.dataTransfer.files)
}
function onPaste(e) {
  const files = e.clipboardData && e.clipboardData.files
  if (files && files.length) {
    e.preventDefault()
    addFiles(files)
  }
}
function onPickFiles(e) {
  const files = e.target.files
  e.target.value = ''
  if (files && files.length) addFiles(files)
}
function removeAttachment(uid) {
  attachments.value = attachments.value.filter((a) => a.uid !== uid)
}
function attachmentPayload() {
  return attachments.value
    .filter((a) => a.status === 'done' && a.path)
    .map((a) => ({ path: a.path, name: a.name || a.path, size: a.size || 0 }))
}

/* ---------------- 输入框左侧「+」：主动选择技能 / 工具 / 快捷控制 ---------------- */

function pickKindLabel(kind) {
  return PICK_KIND_LABELS[kind] || '功能'
}
function pickKindIcon(p) {
  if (p.kind === 'skill') return 'brain'
  if (p.kind === 'tool') return 'tools'
  return p.id === 'kb' ? 'knowledge' : (p.id === 'web' ? 'search' : 'plan')
}
function pickChipTitle(p) {
  const base = p.sub || p.label
  return p.pinned ? `${base}（已固定：每轮自动带上）` : `${base}（仅本轮生效）`
}
function userPickChips(m) {
  const raw = m && m.picks
  if (!raw) return []
  if (Array.isArray(raw)) return raw
  const out = []
  for (const s of raw.skills || []) out.push({ key: 'skill:' + (s.slug || s.name), kindLabel: '技能', label: s.name })
  for (const t of raw.tools || []) out.push({ key: 'tool:' + (t.name || t.label), kindLabel: '工具', label: t.label || t.name })
  for (const q of raw.quick || []) out.push({ key: 'quick:' + (q.id || q.label), kindLabel: '快捷', label: q.label })
  return out
}
function pinStorageKey(sid) {
  return `agentStudio.pinnedPicks.${sid || 'new'}`
}
function savePinnedPicks(sid = currentId.value) {
  try {
    const key = pinStorageKey(sid)
    const pinned = picks.value
      .filter((p) => p.pinned)
      .map(({ kind, id, label, sub }) => ({ kind, id, label, sub, pinned: true }))
    if (pinned.length) localStorage.setItem(key, JSON.stringify(pinned))
    else localStorage.removeItem(key)
  } catch (e) {
    /* 本地存储不可用时忽略 */
  }
}
function loadPinnedPicks(sid) {
  let list = []
  try {
    const raw = localStorage.getItem(pinStorageKey(sid))
    if (raw) list = JSON.parse(raw)
  } catch (e) {
    list = []
  }
  picks.value = (Array.isArray(list) ? list : [])
    .filter((x) => x && x.kind && x.id)
    .map((x) => ({ key: `${x.kind}:${x.id}`, kind: x.kind, id: x.id, label: x.label || x.id, sub: x.sub || '', pinned: true }))
}
function onPick(item) {
  if (!item || !item.kind || !item.id) return
  const k = `${item.kind}:${item.id}`
  const idx = picks.value.findIndex((p) => p.key === k)
  if (idx >= 0) {
    picks.value.splice(idx, 1)
  } else {
    picks.value.push({
      key: k,
      kind: item.kind,
      id: item.id,
      label: item.label || item.id,
      sub: item.sub || '',
      pinned: false
    })
  }
  savePinnedPicks()
}
function removePick(p) {
  picks.value = picks.value.filter((x) => x.key !== p.key)
  savePinnedPicks()
}
function togglePin(p) {
  p.pinned = !p.pinned
  savePinnedPicks()
}
function openFilePicker() {
  if (fileInputEl.value) fileInputEl.value.click()
}
function consumePicks() {
  const picked = {
    skills: picks.value.filter((p) => p.kind === 'skill').map((p) => p.id),
    tools: picks.value.filter((p) => p.kind === 'tool').map((p) => p.id),
    quick: picks.value.filter((p) => p.kind === 'quick').map((p) => p.id)
  }
  const display = picks.value.map((p) => ({ key: p.key, kind: p.kind, kindLabel: pickKindLabel(p.kind), label: p.label }))
  return { picked, display }
}

/* ---------------- 截屏：把屏幕/窗口截成图片附件 ---------------- */

function closeShotPicker() {
  shotPicker.open = false
  shotPicker.loading = false
  shotPicker.sources = []
}
async function startScreenshot() {
  const rt = window.agentRuntime
  if (rt && typeof rt.screenSources === 'function') {
    shotPicker.open = true
    shotPicker.loading = true
    shotPicker.sources = []
    try {
      const list = await rt.screenSources()
      shotPicker.sources = Array.isArray(list) ? list : []
    } catch (e) {
      shotPicker.sources = []
    }
    shotPicker.loading = false
    return
  }
  // 浏览器 / 非桌面环境兜底：用系统录屏选择器抓一帧
  if (navigator.mediaDevices && typeof navigator.mediaDevices.getDisplayMedia === 'function') {
    let stream = null
    try {
      stream = await navigator.mediaDevices.getDisplayMedia({ video: true, audio: false })
      const track = stream.getVideoTracks()[0]
      const video = document.createElement('video')
      video.srcObject = stream
      video.muted = true
      await video.play()
      await new Promise((r) => setTimeout(r, 160))
      const canvas = document.createElement('canvas')
      canvas.width = video.videoWidth || 1280
      canvas.height = video.videoHeight || 720
      canvas.getContext('2d').drawImage(video, 0, 0, canvas.width, canvas.height)
      const blob = await new Promise((r) => canvas.toBlob(r, 'image/png'))
      if (blob) await addScreenshotBlob(blob)
      else showToast('截屏失败，请重试')
    } catch (e) {
      if (e && e.name !== 'NotAllowedError' && e.name !== 'AbortError') {
        showToast('截屏失败：' + (e.message || e))
      }
    } finally {
      if (stream) stream.getTracks().forEach((t) => t.stop())
    }
    return
  }
  showToast('当前环境不支持截屏，请在桌面应用中使用')
}
async function chooseShot(source) {
  shotPicker.open = false
  shotPicker.loading = false
  shotPicker.sources = []
  try {
    const res = await fetch(source.thumbnail)
    const blob = await res.blob()
    await addScreenshotBlob(blob)
  } catch (e) {
    showToast('截屏处理失败：' + (e.message || e))
  }
}
async function addScreenshotBlob(blob) {
  const d = new Date()
  const pad = (n) => String(n).padStart(2, '0')
  const name = `截屏_${d.getFullYear()}${pad(d.getMonth() + 1)}${pad(d.getDate())}_${pad(d.getHours())}${pad(d.getMinutes())}${pad(d.getSeconds())}.png`
  const file = new File([blob], name, { type: 'image/png' })
  await addFiles([file])
  showToast('已截屏并附加到输入框')
}

async function addFiles(fileList) {
  const files = Array.from(fileList || [])
  if (!files.length) return
  const room = MAX_ATTACH_COUNT - attachments.value.length
  if (room <= 0) {
    showToast(`输入框最多添加 ${MAX_ATTACH_COUNT} 个文件`)
    return
  }
  const batch = files.slice(0, room)
  if (files.length > room) showToast(`一次最多添加 ${MAX_ATTACH_COUNT} 个文件，其余已忽略`)
  const stamp = `${new Date().toISOString().slice(0, 19).replace(/[-:T]/g, '')}_${Math.random().toString(16).slice(2, 6)}`
  const items = batch.map((f) => {
    const safe = String(f.name || '未命名文件').replace(/[\\/:*?"<>|\r\n]/g, '_')
    const item = reactive({
      uid: ++attachSeq,
      name: safe,
      size: f.size || 0,
      image: /^image\//.test(f.type || ''),
      path: '',
      status: 'uploading',
      error: ''
    })
    attachments.value.push(item)
    return { f, item, rel: `uploads/${stamp}/${safe}` }
  })
  await Promise.all(items.map(async ({ f, item, rel }) => {
    if (f.size > MAX_UPLOAD_SIZE) {
      item.status = 'error'
      item.error = '文件超过 20MB 限制'
      showToast(`${item.name} 超过 20MB 限制`)
      return
    }
    try {
      const res = await uploadFile('/workspace/upload', f, { path: rel })
      item.path = res.path || rel
      item.size = res.size || f.size
      item.status = 'done'
      emitRefresh('files')
    } catch (e) {
      item.status = 'error'
      item.error = e.message || String(e)
      showToast(`上传 ${item.name} 失败：${item.error}`)
    }
  }))
}

async function send() {
  if (streaming.value) return
  if (attachments.value.some((a) => a.status === 'uploading')) {
    showToast('文件还在上传中，稍等一下再发送')
    return
  }
  if (attachments.value.some((a) => a.status === 'error')) {
    showToast('有文件上传失败，请点 × 移除后重试')
    return
  }
  const text = input.value.trim()
  const attached = attachmentPayload()
  const fullText = text || (attached.length ? '请处理我上传的文件' : '')
  const d = questionDock.value
  if (d && d.customizing) {
    if (!fullText) return
    input.value = ''
    attachments.value = []
    resetInputHeight()
    d.answers.push({ question: d.questions[d.index].title, choice: fullText })
    d.customizing = false
    advanceQuestions()
    return
  }
  if (!fullText) {
    if (picks.value.length) showToast('先输入要做什么，再按 Enter 发送（已选的功能会一起生效）')
    return
  }
  const { picked, display } = consumePicks()
  input.value = ''
  attachments.value = []
  picks.value = picks.value.filter((p) => p.pinned)
  resetInputHeight()
  await sendPrompt(fullText, { attachments: attached, pickDisplay: display, ...picked })
}

async function sendPrompt(text, opts = {}) {
  text = String(text || '').trim()
  if (!text || streaming.value) return false
  error.value = ''
  slowPrompts.value = []
  questionDock.value = null
  let pausedByBudget = false
  let pausedBudget = null
  const userMsg = {
    _k: nextKey(),
    role: 'user',
    content: text,
    attachments: opts.attachments || [],
    picks: opts.pickDisplay || []
  }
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
    startedAt,
    step: null,
    stepCount: 0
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
    sessionStreaming.value = true
    stopping.value = false

    if (!opts.silentUser) messages.value.push(userMsg)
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
          assistant.phase = 'answer'
          kickReveal()
        },
        onEvent: (event, payload) => {
          if (event === 'step') {
            assistant.step = payload
            assistant.stepCount = payload.id || assistant.stepCount
            assistant.phase = payload.phase || assistant.phase
            assistant.phaseAt = Date.now()
            assistant.thinking = true
            scrollToBottom()
          } else if (event === 'tool_call') {
            if (payload.id && assistant.toolCalls.some((c) => c.id === payload.id)) return
            assistant.thinking = true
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
              if (tc.env && tc.env.ok && tc.env.data && tc.env.data.preview && tc.env.data.preview.id) {
                tc.autoOpen = true
                emitRefresh('files')
              }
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
      {
        signal: controller.signal,
        forceBudget: !!opts.forceBudget,
        attachments: opts.attachments || [],
        skills: opts.skills || [],
        tools: opts.tools || [],
        quick: opts.quick || []
      }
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
    sessionStreaming.value = false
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
    if (sid === currentId.value && messages.value.length === 0) await loadSession(sid)
    else await selectSession(sid)
    await autoRunWorkflow()
  } else if (currentId.value && messages.value.length === 0 && !streaming.value) {
    await loadSession(currentId.value)
  } else if (!currentId.value && sessions.value.length) {
    await selectSession(sessions.value[0].id)
  }
}

onMounted(() => {
  if (window.innerWidth < 1100) filesOpen.value = false
  clockTimer = setInterval(() => {
    now.value = Date.now()
  }, 1000)
  loadPinnedPicks(currentId.value)
  bootFromQuery(typeof route.query.sid === 'string' ? route.query.sid : '')
})

// 切换会话时：一次性选择清空，固定（pin）选择按会话恢复
watch(currentId, (sid, old) => {
  if (!old && sid) {
    // 新对话刚创建：当前固定项迁移到新会话键，保持不丢
    savePinnedPicks(sid)
    return
  }
  loadPinnedPicks(sid)
})

watch(
  () => route.query.sid,
  (sid) => {
    if (typeof sid === 'string' && sid && sid !== currentId.value && !streaming.value) {
      bootFromQuery(sid)
    }
  }
)

// 回答结束后解析「问题：1./2./3.」并在输入框上方生成逐题交互条
watch(
  () => {
    const last = messages.value[messages.value.length - 1]
    return last && last.role === 'assistant' && !last.streaming ? `${last._k}|${(last.content || '').length}` : ''
  },
  () => {
    if (streaming.value) return
    const last = messages.value[messages.value.length - 1]
    if (!last || last.role !== 'assistant' || last.answerChoices) {
      questionDock.value = null
      return
    }
    const parsed = parseQuestionOptions(last.content)
    questionDock.value = parsed
      ? { key: last._k, ...parsed, index: 0, answers: [], customizing: false, busy: false }
      : null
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
