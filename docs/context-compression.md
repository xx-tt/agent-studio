# 上下文压缩与占用计量 · 设计与实现细节

> 适用版本：v0.3.3（2026-12-31）
> 目标：让「上下文占用」可信、让「压缩」真的减少模型实际收到的内容，并把上下文区域从界面上降噪。

---

## 1. 现状盘点（先看清楚问题）

### 1.1 现在一轮请求实际发给模型的内容

`app/api/chat.py::_stream_reply` → `_prepare_history` → `_build_history_lc`：

1. `SystemMessage(system_text)`：基础提示词 + 工具清单 + 工作记忆（目标/计划/最近 10 步/最近 10 个产物）+ 长期记忆（最近 30 条）。
2. `SystemMessage(kb_text)`：仅当本轮命中知识库。
3. `SystemMessage("【早期对话摘要…】")`：`ChatSummary.text`（如果有）。
4. 最近 `keep` 条（`m.id > summary.upto_id`）消息，**只取 `role + content` 文本**，经 `to_lc_messages` 变成 Human/AI 消息。
5. 当前用户输入。

随后 Agent 循环（`app/agent/react.py`）在同一轮里不断追加 `AI(tool_calls)` 与 `ToolMessage`，直到模型给出最终回答。

### 1.2 实测（mock 模型，20 轮「长对话」）

```
turn  0 | ctx used=3427 src=estimate hist=349  pct=2.7 | req msgs=2  chars=5648 | compactions=0
turn 12 | ctx used=7615 src=estimate hist=4537 pct=5.9 | req msgs=26 chars=12443 | compactions=0
turn 13 | ctx used=5202 src=estimate hist=2124 pct=4.1 | req msgs=12 chars=8565  | COMPRESSED turns=17 saved=2762
turn 19 | ctx used=7296 src=estimate hist=4218 pct=5.7 | req msgs=24 chars=11967 | compactions=1
manual compress: 已压缩：节省约 3.4k token（估算）
before used=7296 hist=4218 → after used=3812 hist=734
```

### 1.3 问题清单

| # | 问题 | 位置 | 后果 |
|---|---|---|---|
| P1 | 「已用」= 最近一回合**所有模型调用**的 `prompt+completion` 之和（`run.usage` 累加了 ReAct 每一步），且把 `completion_tokens` 也算进上下文 | `chat.py::_add_usage`、`context_snapshot` | 工具调用越多，「已用」虚高；与下一轮实际 prompt 无关 |
| P2 | 手动/自动压缩之后，「已用」仍可能取压缩前的 `usage`（`used_usage + input >= est_total` 恒成立），进度条不动 | `context_snapshot` 第 570–581 行 | 用户点了「立即压缩」，提示省了几千 token，进度条纹丝不动 → 体感「压缩没用」 |
| P3 | 历史消息发给模型时**不含工具调用与工具输出**（只发 `role/content`），但「工具返回」却出现在占用明细里，且 `kind=tools` 的归档把「节省的 token」算进压缩战绩 | `_build_history_lc`、`context_snapshot`、`_compact` a) | 明细失真；「归档工具输出」省的不是上下文，只是数据库与界面卡片 |
| P4 | 自动触发只有两条：`pct >= auto_compact_pct`（默认 80% × 128k ≈ 102k token）或 `pending >= 16 条消息`（约 27 条消息以后） | `_prepare_history` 第 336–339 行 | 绝大多数会话永远不触发自动压缩；触发时也是一次性把 16 条旧消息压成 500 字 |
| P5 | 摘要质量差：只喂 `role/content`（每条约 1500 字、总 14000 字截断）；提示词只说「不超过 500 字」，无固定小节；工具调用与产物路径基本丢失；重复合并时旧摘要被再压缩一次 | `_compact` b) | 摘要留不住关键事实（文件路径、命令、数字），模型继续聊时「失忆」 |
| P6 | `_build_history_lc(kept, summary, limit)` 在 `len(kept) > 60/30` 时直接 `kept[-limit:]`，被切掉的中间消息**既不在摘要里也不在提示里** | `_build_history_lc` 第 152–161 行 | 极端情况下静默丢历史 |
| P7 | 同一轮 ReAct 循环内的工具结果只有单条 12k 字符上限，没有总量上限；10 次工具调用 = 12 万字符进同一次 prompt | `react.py::_cap_output`、`call_model` | 长任务单轮就可能爆上下文，和「跨轮压缩」无关 |
| P8 | 上下文条是带边框/底色/徽标/箭头的一整行卡片，夹在消息区与输入框之间，比输入框还抢眼 | `ChatView.vue` `.ctx-bar`、`styles.css` | 视觉噪音（用户反馈「过于显眼」） |

---

## 2. 目标与不变量

**定义**：`上下文占用` = 下一次请求发送给模型的输入 token 估算
= 系统提示 + （知识库片段）+ 早期摘要 + 近期对话 + 当前输入。
不是「本回合累计消耗」，也不是「输出」；累计消耗仍由预算/费用面板单独展示。

**不变量**：

1. 系统提示（含工作记忆、长期记忆）、最近 `keep` 条消息、当前输入永不压缩、永不丢弃。
2. 摘要覆盖的消息（`id <= summary.upto_id`）不再出现在发给模型的历史里；未覆盖的消息必须原样出现（安全阀截断时要显式告知模型「有 N 条更早消息未发送」），不允许静默丢失。
3. 对外宣称「节省 token」只统计真正减少的 prompt 文本（`kind=turns`）。工具输出归档只叫「归档」，说明它只影响本地存储与界面。
4. 所有估算继续标注「估算」；有模型返回的真实 `usage` 时用它校准，压缩后旧的 `usage` 立即作废。
5. 压缩只搬运、不编造；摘要生成失败时保持原状（不推进 `upto_id`），不阻塞本轮对话。

---

## 3. 度量：把「占用」算对

### 3.1 明细四段

`context_snapshot` 的 `breakdown` 改为：

| 字段 | 含义 | 来源 |
|---|---|---|
| `system` | 系统提示（基础提示词 + 工具清单 + 工作记忆 + 长期记忆） | `_build_system_text` |
| `summary` | 早期摘要 | `ChatSummary.text`（未压缩过为 0） |
| `history` | 近期对话（`id > upto_id` 的消息正文） | `_load_conv` 过滤 |
| `input` | 当前输入（草稿/待发送） | `estimate_tokens(draft)` |

`est_total = system + summary + history + input`。

### 3.2 用真实 usage 校准（修 P1、P2）

- `_add_usage`：每收到一次模型返回的 `usage_metadata`，累加 `prompt_tokens/completion_tokens`（费用口径不变），同时**覆盖** `last_prompt_tokens = input_tokens`、`model_calls += 1`（上下文口径取最后一次调用的输入规模）。
- `_estimate_usage_fallback`：模型没返回 usage 时 `last_prompt_tokens = prompt_tokens` 且 `estimated=True`（不用于校准）。
- 存进 `Message.meta.usage.last_prompt_tokens`；`governance.session_usage()` 的 `last` 增加 `last_prompt_tokens`。
- `context_snapshot`：
  - `usage_fresh` = 最后一次回复带非估算的 `last_prompt_tokens` **且** `compactions` 里没有比该回复更新的记录（压缩会让旧调用的 prompt 数失效）。
  - `usage_fresh` 时：`calibrated = last_prompt_tokens + input_tokens`；若 `calibrated >= est_total` 则 `used = calibrated, source="usage"`，否则退回估算 `used = est_total, source="estimate"`。
  - 否则：`used = est_total, source="estimate"`。
  - 保持 `estimated = (source != "usage")`、`used_base = max(0, used - input_tokens)` 两个既有约定。
- 效果：压缩完立刻回到估算口径，进度条随摘要变短而下降；下一次回复后 `usage` 反映压缩后的真实 prompt，再校准回来。

---

## 4. 两层压缩

### 4.1 跨轮：早期对话 → 阶段摘要（持久化）

**触发**（`_prepare_history`，`pending` = `id > upto_id` 且不在最近 `keep` 条内的消息）：

| 条件 | 阈值 | 说明 |
|---|---|---|
| 百分比 | `base_tokens / window >= auto_compact_pct`（默认 80%，省 token 模式 ≤60%） | 接近窗口上限，原有逻辑 |
| 历史预算 | `summary + history >= HISTORY_SOFT_CAP`（普通 12,000 token，省 token 模式 6,000） | 新增：窗口很大时也能保持历史精简 |
| 条数兜底 | `len(pending) >= 16` | 新增前的兜底，保留 |

任一满足且有 `pending` 才执行；`keep = 10`（省 token 模式 6），`keep` 内消息永不动。

**摘要生成**（`_summarize_pending`）：

- 转写 `_transcript_entries(pending)`：
  - `用户：{content[:1200]}`
  - `助手：{content[:1200] 或（无正文）}`，若 `meta.tool_calls` 存在，逐条追加：
    `· 工具 {name}({args JSON ≤180 字}) → {成功/失败}：{summarize_output(output, 180)}`
  - 这样 assistant 只说「已处理」而实际靠工具完成的事情，文件路径/命令/结果仍能进摘要。
- 按条目打包成 ≤ 14000 字的块，逐块调用模型（每块都把「当前摘要 + 本块对话」合并）；最多 `MAX_SUMMARY_CALLS = 6` 块，剩下的消息本轮不压（`upto_id` 只推进到最后一条被摘要覆盖的消息）。这样手动压缩一个超长会话也不会丢信息或无限调用。
- 摘要提示词（`_summary_prompt`）：

```
你负责压缩对话历史，生成一份供后续对话继续使用的阶段摘要。把「已有旧摘要」和「需要合并的新对话」合并为一份更新后的摘要。
要求：
1. 只保留对后续任务有用的信息；不编造未出现的事实，不写寒暄与客套话。
2. 以下内容必须原样保留：用户目标与约束/偏好、关键数字与结论、已做出的决定、文件与产物路径、命令、未解决的问题与下一步。
3. 对话中的「· 工具 名称(参数) → 结果」是工具调用记录：把关键结果写进对应小节，不要编造结果。
4. 用中文按以下小节输出，某节没有内容写「无」；总长不超过 1200 字：
【目标与约束】
【已完成与结论】
【文件与产物】
【未完成与下一步】
【工具调用要点】

【已有旧摘要】
{旧摘要或「无」}

【需要合并的新对话】
{transcript}
```

- 硬上限 `SUMMARY_MAX_CHARS = 1600` 字（超过截断，防止摘要本身膨胀）；`temperature=0.2`。
- 任一块失败/空返回：整体放弃、不写库、不推进 `upto_id`（自动压缩只记日志；手动压缩在返回消息里说明失败）。
- 成功后：`ChatSummary.upto_id = 最后一条被覆盖消息的 id`，`text = 新摘要`，并记录 `compactions(kind="turns", count=被覆盖条数, tokens_before=旧摘要+被覆盖消息的估算, tokens_after=新摘要估算, summary=新摘要[:400])`。
- **安全阀**（修 P6）：`_build_history_lc` 不再静默截断；若 `len(kept) > limit`（只可能出现在摘要连续失败等异常），只发最近 `limit` 条并在摘要消息后附一条 `SystemMessage("【提示】因上下文窗口限制，较早的 N 条消息未发送。")`。

### 4.2 同轮：ReAct 循环内的工具结果裁剪（修 P7）

`app/agent/react.py::call_model` 在 `llm.ainvoke` 前构造「模型视角」的消息副本（不改 state）：

- 只处理当前轮（最后一条 `HumanMessage` 之后）的 `ToolMessage`；预算 `TURN_TOOL_CHARS = 12,000` 字符（省 token 模式 6,000），按从新到旧累加。
- 放不进预算的旧工具结果替换为统一信封：
  `ok("较早的工具结果已省略以节省上下文：{name}（原 N 字符）。摘要：{summarize_output(out, 220)}", {"pruned": True, "tool": name, "chars": N})`
- 最新一条即使超预算也保留原文（实际已被 `_cap_output` 截到 12k/6k）。
- 配置在每次图构建后懒加载一次（`get_gov_config`），避免每一步都读库。
- 好处：一轮里连续 5 次大输出，模型始终只看到最近约 12k 字符的工具结果 + 早期结果的摘要行；state 不动，落库/界面仍完整。

### 4.3 旧消息里的工具输出归档（定位澄清）

`_compact` a) 仍然执行：把 `最近 keep 条之外` 的消息 `meta.tool_calls[].output >= 800 字` 的原文存入 `tool_archives`，`meta` 里替换为摘要信封 + `archive_id`（界面可「展开原文」）。

- 它**不改变模型提示**（历史本来就不含工具输出），只减小数据库与界面卡片体积 → 记录 `kind="tools"`，`summary` 写明「归档 N 条旧消息里的工具输出（原文已存本地，可回看；不影响模型上下文）」，**不计入 `saved_tokens`**。
- `_compressed_payload` / `POST /sessions/{id}/compress` 的 `saved_tokens` 只累加 `kind="turns"`；前端文案对 `tools` 不再显示「节省约 X token」。

---

## 5. 接口与界面

### 5.1 接口变更（向后兼容）

- `GET /sessions/{id}/context`：
  - `breakdown` 由 `{system, history, tools, input}` 改为 `{system, summary, history, input}`；
  - 新增 `history_soft_cap`（当前生效的历史预算 token 数）；
  - `breakdown_note` 改为「明细为本地估算（按字符折算）：系统提示、早期摘要、近期对话与当前输入之和」；
  - `usage.last` 增加 `last_prompt_tokens`；
  - 其余字段不变。
- `compressed` SSE 事件 / 压缩记录：`saved_tokens` 只算摘要压缩；`tool_count` 仍表示归档条数。
- `POST /sessions/{id}/compress` 的 `message` 按实际发生的事组合：`已压缩 N 条早期消息，节省约 X token（估算）` + `归档 M 条旧消息里的工具输出（原文可回看）`；什么都没发生则提示「当前没有可压缩的更早对话」。

### 5.2 上下文区域降噪（修 P8）

- `.ctx-bar` 去掉卡片外观：无边框、无底色、高度 22px、字号 11px、`color: var(--text-3)`；悬停才提到 `text-2`，保留 `focus-visible` 焦点环与整行可点。
- 常态只显示 `上下文` + 1px–3px 的细进度线 + 百分比（如 `2.4%`），完整数字（`3.1k / 128.0k`）与估算口径放进 `title` 与明细面板；
- 达到 80%（黄）/ 95%（红）时才显示 `已用 / 窗口 · 百分比` 并使用告警色；
- 去掉条上的「窗口估算 / 估算」徽标（明细面板底部那句 `窗口 128.0k 按模型名估算，可在「设置」修改` 与悬停提示已覆盖）；
- 明细面板分项标签改为：系统提示 / 早期摘要 / 近期对话 / 当前输入；
- 明细底部说明：`明细为本地估算（按字符折算） · 窗口 128.0k 按模型名估算，可在「设置」修改 · 达到 80% 或历史超过 12.0k token 自动压缩并变黄，95% 变红`。

---

## 6. 参数表

| 常量 | 值 | 位置 |
|---|---|---|
| `RECENT_KEEP` / `SAVER_RECENT_KEEP` | 10 / 6 条消息 | `chat.py` |
| `MANUAL_KEEP` | 4 条消息 | `chat.py`（手动压缩） |
| `HISTORY_SOFT_CAP` / `HISTORY_SOFT_CAP_SAVER` | 12,000 / 6,000 token | `chat.py` |
| `PENDING_COUNT_FALLBACK` | 16 条 | `chat.py` |
| `TRANSCRIPT_MSG_CHARS` | 1,200 字/条 | `chat.py` |
| `TRANSCRIPT_CHUNK_CHARS` | 14,000 字/块 | `chat.py` |
| `MAX_SUMMARY_CALLS` | 6 块/次 | `chat.py` |
| `SUMMARY_MAX_CHARS` | 1,600 字 | `chat.py` |
| `TURN_TOOL_CHARS` / `TURN_TOOL_CHARS_SAVER` | 12,000 / 6,000 字符 | `react.py` |
| `PRUNE_SUMMARY_CHARS` | 220 字 | `react.py` |

## 7. 数据与兼容

- 不新增表、不改列：`chat_summaries(text, upto_id)`、`compactions(kind/count/tokens_*/summary/archives)`、`tool_archives` 原样使用。
- 旧版本生成的 500 字摘要继续作为「已有旧摘要」参与下一次合并，直到被新格式替换。
- 旧消息 `meta.usage` 没有 `last_prompt_tokens` 时视为无校准（走估算），不报错。
- `breakdown` 键变化只影响前端展示与测试断言，已同步更新。

## 8. 验证计划（`compress_test.py`）

1. 计量：回复后 `source` 口径正确；`breakdown` 四段之和 = `est_total`（未压缩、无草稿时）；模拟大用量模型（usage 大于估算）时 `used = last_prompt + input` 且 `source=usage`。
2. 自动压缩（历史预算）：连续长回复使历史超过 12k token → 触发一次 `turns` 压缩，`keep` 保持、发往模型的 prompt 变为「摘要 + keep 条」，下一次请求不再含被摘要的原始消息，`used` 明显下降。
3. 自动压缩（百分比）：小窗口（如 4k）+ 80%，验证按窗口比例触发。
4. 摘要内容：mock 记录的摘要请求里包含 `【已有旧摘要】`（第二次压缩时）、`【需要合并的新对话】`、工具调用行 `· 工具 fs_read(...) → 成功：...`；返回的结构化五节摘要完整保存（>500 字不截断），下次请求的早段 SystemMessage 即该摘要。
5. 压缩后计量：模拟真实 usage 的会话在压缩后 `source` 回退为 `estimate`、`used` 立即下降（旧 usage 失效）；下一轮回复后重新以 usage 校准。
6. 安全阀：手工构造 `kept > limit` 场景（或直接调用 `_build_history_lc`）确认出现「较早的 N 条消息未发送」提示而非静默丢弃。
7. 手动压缩：4 条消息以内返回「没有可压缩」；多于 4 条压缩其余并返回 `saved_tokens`；`tools` 归档事件 `tokens_saved` 不计入 `saved_tokens`，且 `message` 文案区分「压缩」与「归档」。
8. 同轮裁剪：模拟一轮 2 次大输出（每次 ~9k 字符）→ 第三次模型调用的请求里较早那条 ToolMessage 已变为 `pruned` 信封，最近一条保持原文，总工具字符 ≤ 预算 + 摘要；正常短对话不受影响。
9. 回归：`gov_test.py`、`flow_test2.py`、`ui_flow_test.py`、`ui_polish.py`、`ui_resize.py`、`ui_tools.py`、`ctx_ui_test.py`（按新文案更新）。
