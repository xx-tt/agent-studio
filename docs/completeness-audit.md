# 完整度审计报告（v0.3.5，2026-12-31）

> 性质：只读审计，不改代码。目标是把「看起来做完了」和「真的闭环了」分开，把半成品、残留、不一致的地方逐条列出来。
> 处理结果：**v0.3.6 已把 A 类 10 条、B 类 12 条全部修完**（对照见文末「八、修复记录」）；C 类属已声明边界，不在本轮范围。
> 审计对象：`D:\AgentTest` 当前工作区（0.3.5，含 `releases/AgentTest-v0.3.5.zip`）。

---

## 一、怎么查的

**通读**

- 后端：`main.py`、`api/` 9 个模块（chat / sessions / settings / tools / workspace / workflows / kb / governance / health）、`core/` 9 个模块、`tools/` 15 个文件、`agent/react.py`、`agent/prompts.py`、`db/`、`llm/gateway.py`、`server.py`、`requirements.txt`。
- 前端：`App.vue`、`router.js`、`api/client.js`、8 个页面（Chat 2276 行 / Workspace / Knowledge / Workflows / Canvas / Tools / Audit / Settings）、6 个组件、`utils/`、`styles.css`（6844 行）的主题变量段。
- 桌面与发布：`desktop/main.js`、`preload.js`、`package.json`、`scripts/package.ps1`、`scripts/make-shortcuts.ps1`、`一键安装.bat`、`启动Agent.bat`、`打包发布.bat`、`使用说明.txt`。
- 文档：`README.md`、`docs/agent-platform-design.md`、`docs/context-compression.md`。

**机器核对**

| 检查 | 方法 | 结果 |
|---|---|---|
| 后端可编译 | `python -m compileall app server.py` | 通过，无语法错误 |
| 工具注册 | 导入 `app.tools` 读 `_REGISTRY` | 23 个，与 README 一致；23 个全部有 `TOOL_LIMITS` |
| 图标 | 抽取 `AppIcon.vue` 图标表 × 全部模板/JS 引用 × `utils/icons.js` 映射 | 45 个定义；使用处的名字全部有定义；23 个工具→图标映射齐全 |
| 接口对账 | 前端 62 处 `api.*` 调用 × 后端 59 条路由 | 全部对得上（唯一「未匹配」是 `AuditView` 的 `/changes${qs}` 动态拼接，误报） |
| 发布包 | 解包 `AgentTest-v0.3.5.zip` | 1.12 MB；无 `.venv/node_modules/data/electron-data/icon-concepts`；包内 `使用说明.txt` 为脚本按 0.3.5 生成 |
| 文档对实物 | 版本号、包大小、图标描述、依赖自检清单 | 发现 5 处不一致（见 A9、A10） |

**未做**：本轮未启动浏览器重跑 UI 回归（只审不改）；既有回归基线见 README「验证」段。

---

## 二、总体判断

功能面是**齐的**：8 个页面、23 个工具、审批四要素、上下文压缩与治理闭环、工作区回滚、审计、知识库、工作流/画布、便携安装与发布包都在，核心链路没有断点，安全和审批没有绕过路径。

不完善集中在**「收尾的一致性」**四类：

1. **删除与状态残留**：删会话留下的孤儿数据、并发保护缺失、跨会话弹窗串台；
2. **交互收尾不统一**：确认弹窗一半自绘一半系统原生、会话删除没有确认、模型配置不能编辑、产物只能看不能下载/删除；
3. **视觉两个体系**：应用图标已换成黑金星芒，但界面主色、用户气泡、生成的 PPT/Excel/图表/预览 HTML 仍是蓝色（`styles.css` 里 150 处引用 `--primary`）；
4. **文档与元数据陈旧**：README 仍有一段在描述旧的蓝色回环图标、zip 大小、`使用说明.txt` 版本、`package.json` 版本等。

共 **A 类 10 条**（建议尽快修）、**B 类 12 条**（小修与整洁）、**C 类 8 条**（已声明边界）。

---

## 三、A 类：建议尽快修

### A1 删除会话留下孤儿数据（含已删除对话的工具原文）

- 位置：`backend/app/api/sessions.py:116-125`
- 现状：`delete_session` 只删了 `Message / ChatSummary / SessionMem / TaskPlan / WorkflowRun / Artifact / FileChange`，没有删 `ToolArchive`（`tool_archives`，存的是写操作/命令/网页工具输出的**原文**）、`Compaction`（`compactions`），也没有清 KV 里的 `gov.budget.<sid>`、`gov.approvals.<sid>`、`gov.net_hosts.<sid>`（前缀定义见 `backend/app/core/governance.py:37-39`）。
- 影响：
  - 用户删了对话，但压缩归档的工具原文、压缩摘要仍在数据库里，属于**隐私残留**（界面上已看不到入口）；
  - `settings` 表随会话数只增不减；
  - 审计页/统计没有入口能看到这些残留，问题会长期潜伏。
- 建议：把 `ToolArchive`、`Compaction` 加入删除列表；用 `kv_items` 前缀删掉三个 KV（`LIKE 'gov.budget.<sid>'` 等）；顺手在 `settings` 里加一个「清空已删除会话残留」的一次性清理或启动时自愈。

### A2 同一会话并发对话没有保护

- 位置：`backend/app/api/chat.py:55`（`_ACTIVE`）、`:836`（`_ACTIVE[session_id] = ctx`）、`:1002`（路由入口）
- 现状：入口直接新建 `RunContext` 并覆盖 `_ACTIVE[session_id]`，不检查该会话是否已有运行中的流。前端只在单页内用 `streaming` 锁，管不住两个窗口 / 两个标签页 / 双击 / 脚本调用。
- 影响：两条流同时跑同一会话 → 消息交错写入、上下文各自计算；`/stop`（`:1023-1029`）只能找到后一个 `ctx`，前一条流停不下来；`slow` 选择也可能打到错的运行上。
- 建议：入口处 `if session_id in _ACTIVE: raise HTTPException(409, "该会话正在生成中")`；返回 409 后前端提示「当前会话正在生成」。若产品想支持「打断旧的重发」，则明确做成 `ctx.stop()` + 等待旧流退出再接管，而不是静默覆盖。

### A3 切换到别的会话时，预算暂停卡等弹窗状态不清（会把上一会话的提问发给当前会话）

- 位置：`frontend/src/views/ChatView.vue:1851-1863`（`selectSession`）、`:691`（`budgetAsk` 卡片）、`:1381-1390`（`continueWithBudget`）
- 现状：`selectSession` 重置了 `error / workflowRun / memory / lastComplexity / slowPrompts`，但没有清 `budgetAsk`、`compressionModal`、`archiveModal`（`newSession` 里清了 `budgetAsk`，`removeSession` 也没清）。
- 影响：在会话 A 触发预算暂停 → 切到会话 B → 暂停卡还在，点「继续本次」执行 `sendPrompt(budgetAsk.text)`，用的是 `currentId`（现在是 B）——**A 的提问被发进 B**；即使点「提高预算」，rais 的也是 B 的预算。压缩/存档弹窗也会跨会话挂着。
- 建议：`selectSession` 开头统一清空这三个状态（以及 `ctxDetailOpen` 建议保留但 `refreshContext` 已会刷新）；更稳的做法是把 `budgetAsk` 绑上 `sessionId`，`continueWithBudget` 先校验 `budgetAsk.sid === currentId`。

### A4 画布两处逻辑缺陷

- 位置：`frontend/src/views/CanvasView.vue:400-431`（`nodesFromSteps`）、`:299-308`（`addNode`）、`:375-385`（`addEdge`）
- 缺陷 1（id 冲突）：节点 id 用 `n${seq++}`，载入已保存的画布后只做 `seq = Math.max(seq, out.length + 1)`，按「节点个数」而不是「已有 id 的最大编号」推进。例：保存过 `n2 / n3` 两个节点 → 重新打开 `seq = 3` → 新增节点 id 也是 `n3` → Vue `:key` 冲突、连线指到错节点。
- 缺陷 2（成环判断太晚）：`addEdge` 先 `edges.value = edges.value.filter(...)` 删掉旧连线，再 `if (reaches(to, from))` 判断成环并 return。被拒的这次连线虽然没有加进去，但原来那条合法连线已经被删了。
- 建议：载入时取 `max(id 中的数字) + 1` 作为 `seq`；`addEdge` 先做 `reaches` 判断，通过后再改 `edges`。

### A5 产物只能看，不能下载、不能删除，也没有统一入口

- 位置：`frontend/src/components/PreviewDrawer.vue:33-49`（预览体无下载按钮）、`backend/app/api/workspace.py:334`（`GET /api/artifacts`）、路由清单（无 `DELETE /api/artifacts/{id}`）
- 现状：预览抽屉只有「复制路径 / 在文件夹中显示」（后者仅在 Electron 下可用；浏览器里根本拿不到文件）；docx / xlsx / pptx 只有自绘 HTML 摘要，没有「下载原文件」；后端没有删除产物接口；`GET /api/artifacts` 前端从未调用。
- 影响：用户生成了一堆产物后，磁盘 `data/workspace` 只增不减，应用内没有任何删除或清理入口；在浏览器 / 分享场景里拿不到原文件；删掉会话时产物记录会随会话一起删（`sessions.py:121`），但磁盘文件还留着，反而变成只能去工作区目录里翻的「孤儿文件」。
- 建议：抽屉头部加「下载原文件」（`fetchBlob('/artifacts/{id}/file')` + `a.download`，与工作区下载同法）；补 `DELETE /api/artifacts/{id}`（删记录 + 可选删文件，须确认）；可用 `GET /api/artifacts` 做一个「产物」列表或并入任务抽屉的「全部产物」。

### A6 确认与改名交互不统一：会话删除无确认，5 处用系统原生弹窗

- 位置：
  - 会话删除：`frontend/src/views/ChatView.vue:21` 按钮 + `:1890-1906` `removeSession` —— **点一下即删**整段对话，没有确认（比删一条知识库文档还轻）；
  - `window.confirm`：`KnowledgeView.vue:210`、`WorkflowsView.vue:264`、`SettingsView.vue:313`、`ChatView.vue:1642`（撤销全部改动）；
  - `window.prompt`：`CanvasView.vue:295`（双击改节点标题）。
- 影响：应用里已经有统一的自绘 modal（工作流编辑/运行、预算卡、压缩弹窗、审计详情），这几处冒出系统原生窗口，观感就是「没做完」；会话误删的代价还很大。
- 建议：抽一个 `ConfirmDialog` / `useConfirm()`（可复用现有 `.modal-mask / .modal-card` 样式），替换 4 处 confirm 与会话删除；画布节点标题本来右侧属性面板就有输入框，双击改为聚焦到面板输入框即可去掉 `prompt`。

### A7 模型配置不能编辑；删除默认配置后没有兜底

- 位置：`backend/app/api/settings.py:79-100`（`PUT` 已支持改 name / base_url / model / api_key / is_default）、`:103-109`（`DELETE`）、`frontend/src/views/SettingsView.vue:25-31`（只有测试 / 设为默认 / 删除）
- 现状：
  - 想换 Key、换模型名、改错 Base URL，只能删掉重建；
  - 删掉当前默认配置后不会把任何一条提升为默认，界面上的「默认」标签直接消失（后端 `_resolve_target` 会退回按 id 最早一条，用户看不出来当前用的哪条）。
- 建议：设置页加「编辑」（名称 / 模型 / Base URL / 新 Key 留空不改），复用现有 `PUT`；`delete_config` 删除默认时自动把同 kind 最早一条设为默认，或至少返回提示让用户选择。

### A8 品牌色分裂：图标已是黑金，界面与生成物仍是蓝色

- 位置：
  - 主题变量：`frontend/src/styles.css:16-19`（浅色 `--primary: #3b6ef6`、`--primary-soft: #eef3ff`、`--primary-ring`）、`:56-59`（深色 `#6b8cff`），全站 150 处 `var(--primary…)` 引用；`--user-bg` 等用户气泡色也偏蓝灰（`:37-40`、`:71-74`）；另有三处硬编码蓝阴影 `:375`（主按钮）、`:1445`（预览框 `drop-shadow`）、`:6564`（发送按钮悬停）；
  - 生成物：`backend/app/core/artifacts.py:18` `PALETTE = ["#3B6EF6", …]`，并硬编码在 docx 表格底纹 `:477`、xlsx 表头 `:555`、matplotlib 主色 `:629`、图表 SVG `:811`、预览 HTML `:945-967`（`.cover .bar`、`.tbl th`、`.kpi .v`、`.slide-head i` 全是 `#3b6ef6`）。
- 影响：应用图标 / 侧栏品牌位是暖黑底 + 香槟金，界面按钮、进度条、审批高亮、生成的 PPT / Excel / 图表 / 预览页却是一整套蓝——两个产品拼在一起；用户此前也明确说过蓝色调「有半成品测试氛围」。
- 建议：这次改动面其实很小——所有界面颜色都走变量，把 `--primary / --primary-hover / --primary-soft / --primary-ring`（深浅两套）换成暖金 / 琥珀系（例如 `#C8963E / #B4832F / #FBF4E4 / rgba(200,150,62,.18)`，深色 `#E8B65A` 等），再统一 `--user-*` 的中性灰蓝为暖灰；`artifacts.py` 的 `PALETTE` 首位与 4 处硬编码同步换掉。改完做一次深浅色对比度检查即可。

### A9 文档与版本元数据陈旧、互相矛盾

- 位置与现状：
  1. `README.md:106` 仍写着「应用标识 ＝ 圆角方底 + 圆角三角回环（ReAct 循环）+ 菱形中枢…生成 `icon-16/24/32/48/64/128/256/512.png`」，与 `:102` 刚写的黑金星芒条目直接矛盾，且 `desktop/assets/` 实际只有 `icon-64/128/256/512.png`、`icon.png`、`icon.ico`。
  2. `README.md:42` 写 zip「约 0.8 MB」，实物 `releases/AgentTest-v0.3.5.zip` 是 1,124,022 字节（约 1.07 MiB）。
  3. 仓库根 `使用说明.txt:1` 还是「便携版 v0.3.3」（包内那份由 `package.ps1` 生成、是 0.3.5，所以只有根目录这份旧）。
  4. `frontend/package.json:4`、`desktop/package.json:3` 还是 `0.1.0`；`scripts/package.ps1:6` 的兜底值还是 `0.3.0`。三处都只在读不到 `config.py` 或看元数据时才会暴露，但都属于「版本号多处写死」的隐患。
  5. `README.md:28` 目录说明只列了 `agent-platform-design.md` 与 `github-research.md`，漏了 `context-compression.md` 和 `icon-concepts/`。
- 建议：删掉或改写 README:106 那段（合并进 0.3.5 条目）；zip 大小改为「约 1.1 MB」或干脆不写死；根目录 `使用说明.txt` 让 `package.ps1` 同步回写一份，或直接删掉改为指向包内；`package.json` 与 `package.ps1` 兜底版本改为跟随 0.3.5；README 目录树补齐 docs 列表。

### A10 一键安装的依赖自检漏了 4 个运行时必需模块

- 位置：`一键安装.bat:52` 的 `import` 自检（18 个模块）；`README.md:40` 写「校验全部核心包而不只 4 个」；`backend/requirements.txt` 实际有 23 项。
- 现状：自检清单缺 `aiosqlite`（SQLAlchemy 异步 SQLite 必需，缺了则启动即报错）、`httpx`、`multipart`（`python-multipart` 的 import 名）、`langchain_core`。
- 影响：如果某次 pip 只装了一半（中断、网络半通），自检会误判「已就绪」，跳过安装，用户启动后看到的是 500 或启动失败，而不是安装脚本报错。
- 建议：把这 4 个 import 名补进自检；更好的是把自检改成「逐项打印缺哪个包」，出错能直接定位。

---

## 四、B 类：建议优化（不阻塞使用）

| # | 位置 | 现象 / 影响 | 建议 |
|---|---|---|---|
| B1 | `backend/app/api/sessions.py:101`；`frontend/src/views/ChatView.vue:1-30` | 后端有 `PATCH /sessions/{id}` 重命名，前端**没有入口**；会话列表无搜索/筛选；`GET /messages` 全量正序返回，长会话首屏与切换会变慢 | 会话条目加双击改名（或菜单）；会话多时加标题过滤；消息接口支持 `limit/before` 分段，前端先取最近 N 条向上加载 |
| B2 | `frontend/src/views/AuditView.vue:109-114` | 筛选白名单 18 项，缺 `remember / task_memory / plan_task / update_plan`（这些确实会写审计，见 `memory_tools.py:28,79`、`plan_tools.py:157,236`），却包含永远不会产生审计行的 `web_search / http_request`（这两个工具不写审计） | 让筛选项从后端审计表实际出现的 tool 去重生成，或至少补齐/修正清单 |
| B3 | `frontend/src/views/ToolsView.vue:29-30` | `blocked_reason` 后面的文案写死「去『设置 → 命令执行』里开启总开关」，对 `shell_exec` 成立，对浏览器类工具被阻塞时是误导 | 按工具分组给不同指路文案，或后端 `blocked_reason` 自带 `hint` |
| B4 | `backend/app/api/tools.py:77-78`；`settings.py:128-129`；`workflows.py:183-207` | `/tools/{name}/run` 不检查工具 enabled；`test_config` 直接把 `str(exc)[:500]` 回给前端；`advance_run` 不夹 `step_index` 上限，`cancel_run` 能把 `done` 改成 `cancelled` | run 前先查开关；错误按类型给友好文案（不泄露原始堆栈）；`step_index = min(max(0, …), len(prompts))`；`cancel_run` 仅对 `running` 状态生效 |
| B5 | `backend/app/core/kb.py:128-153` | 每次 `search` 都把全部 chunk 重新 `tokenize` + 算 BM25，无缓存、无倒排；文档上百后每次提问都会卡 | 至少对分词结果做进程内缓存（按 chunk id + 更新时间），或建倒排索引；属 M3 的既定方向 |
| B6 | `backend/app/api/chat.py:747`、`:824`；`api/governance.py:30`；`core/governance.py:455-460` | 预算载荷三处各写一遍（内联 / `_budget_payload` / `_budget_out`）；`session_usage` 的 `if est: … else: …` 两个分支代码完全相同 | 保留 `governance._budget_out` 一处；删掉冗余分支（疑似本想区分估算与真实用量） |
| B7 | `frontend/src/views/WorkspaceView.vue:61`、`:165-168`、`:298-323` | `blobToText` 定义未使用；`openFile` 每次创建 objectURL 不 `revoke`（切文件会累积）；文本预览固定 `TextDecoder('utf-8')`，GBK 文本乱码（后端 `core/extract.py` 已有多编码探测）；`<tr>` 上设 `padding-left` 不生效，层级缩进没画出来；上传 20MB 上限（后端 `workspace.py:108`）界面未提示 | 删死代码；打开新文件/关闭预览时 revoke；GBK 回退解码或让后端统一转 UTF-8；缩进改到第一个 `td`；拖拽区补「单文件 ≤ 20MB」 |
| B8 | `frontend/src/views/SettingsView.vue:252-261` | `message` 提示永不自动消失（`notify` 无定时器），`sec` 4.5s 消失——同一页两种行为，成功提示会一直挂在顶部直到下一次操作 | 统一成带定时的 `notify`，或都手动关闭 |
| B9 | `desktop/main.js:186`、`:258-267` | `backgroundColor: '#f5f6f8'` 固定浅色，深色主题用户启动瞬间闪白；后端启动失败要等满 30s 心跳超时（子进程若立即崩溃，30s 白等） | 按 `nativeTheme.shouldUseDarkColors` 选底色或 `#0f1115` 过渡；给 `backendProc` 加 `exit` 早退信号，崩溃立即报错 |
| B10 | `backend/app/main.py:78`；`desktop/main.js:213-219` | SPA 回退用 `str(candidate).startswith(str(_dist_resolved))` 判断包含关系（同前缀兄弟目录理论上可绕过，如 `dist` vs `dist2`）；`show-item` IPC 不校验路径范围（本机可信，风险低） | 改用 `candidate.is_relative_to(_dist_resolved)`；IPC 可限制在 `data` / `downloads` / 授权目录内 |
| B11 | 仓库根 | 没有任何 `tests/` 目录，全部验收脚本（`ui_polish2.py`、`tools_test.py`、`flow_test2.py` 等）都在 `%TEMP%\wbtest2`；README 引用了这些脚本的通过数，但别人拿到仓库无法复现 | 至少把「mock 后端 + 审批流 + 接口冒烟」三支脚本收进 `tests/` 并在 README 写运行方式；UI 脚本可留作本地不进包 |
| B12 | `frontend/src/main.js:2`；`frontend/package.json` | 注册了 `pinia` 但全项目没有任何 `defineStore` / store 使用，属未使用依赖（增加包体与概念负担） | 要么删掉依赖与注册，要么在真正需要跨页状态（如全局任务状态）时再用 |

---

## 五、C 类：已声明边界（不是缺陷，按路线图推进）

| # | 边界 | 出处 |
|---|---|---|
| C1 | 检索是 BM25 关键词（中文双字切分），**没有** embedding / Chroma 向量检索 | README「当前进度」M3、`已知边界` |
| C2 | 工作流是线性步骤 + 参数占位，**没有**分支 DSL → LangGraph 编译 | 同上 M4 |
| C3 | 画布节点可拖拽/连线，**没有**条件分支、loop 等复杂图；执行按链式顺序 | 同上 M5 |
| C4 | **没有** PyInstaller `server.exe` + electron-builder `setup.exe`；`desktop/main.js:71-75` 的 `app.isPackaged` 分支目前是死路径，`packaging/` 为空目录 | 同上 M6、设计文档 §12 |
| C5 | 浏览器五工具只做了 `browser_open` 的真实站点全链路；`click / type / screenshot / extract` 只覆盖注册、提示一致性与审批路径 | README「已知边界（v0.3.1）」 |
| C6 | 上下文摘要是模型生成，无人工盲评；usage 校准只在 mock 下验证；预览图表是自绘 SVG 近似，不是 PPT 像素级还原 | README「已知边界（v0.3）」、设计文档 §19.7 |
| C7 | 工具开关粒度是「整个工具」，没有参数级/目录级白名单；不做登录（单人本机，`owner_id` 预留） | README「已定的关键决策」 |
| C8 | 待审批卡 / 思考球 / 工具卡动效未做录屏验证（只做了静态样式与层叠检查） | 设计文档 §21.5 |

---

## 六、已核对、确认没有问题的点（避免误报）

- **接口对账**：前端 62 处 `api.*` 调用与后端 59 条路由全部能对上，没有「调了不存在的接口」；上传/取文件/流式对话走的是 `uploadFile / fetchBlob / streamChat` 三个包装函数，也不存在断链。反向只有两条接口前端确实没用：`GET /api/artifacts`（见 A5）与 `POST /api/tools/{name}/run`（工具页的调试/试跑入口，目前界面上没有按钮）。
- **工具与限额**：23 个工具全部有 `TOOL_LIMITS`、全部有默认开关；`WRITE_TOOLS` 10 个与审批路径一致；`/tools/{name}/run` 在没有 `RunContext` 时审批会落到 reject（`approval_denied`），**不能**用来绕过审批。
- **安全底线**：写操作全部走 `ctx.ask` 四要素；`shell_exec` 默认关 + 白名单 + 危险正则 + 不经 shell；`http_request` 拒内网并可对 DNS 结果校验；路径统一走 `resolve_in_roots`；API Key Fernet 加密落库；桌面端每次启动随机 token 且只绑 `127.0.0.1`；`/api/health` 是唯一免 token 路由且不含敏感信息。
- **图标**：45 个图标定义齐全，模板与 JS 中出现的图标名全部有定义，未发现空图标；`BrandMark` / `favicon` / `icon.svg` 几何一致。
- **取消与中断**：`_stream_agent` 的队列 + 任务 `cancel()` 收尾完整，客户端断开不会让图在后台空转；`/stop` 会拒绝待审批并让流在下一分片收尾。
- **发布包**：`AgentTest-v0.3.5.zip` 内容干净（无依赖、无数据、无 `icon-concepts`），包内 `使用说明.txt` 版本正确；安装脚本的 robocopy 排除项与 package.ps1 一致。

---

## 七、建议处理顺序

1. **数据与状态（A1 A2 A3 A4）**：都是小改动、低风险，但都可能导致「数据删不干净 / 消息发错会话 / 画布连线丢失」。
2. **交互一致性（A5 A6 A7）**：确认弹窗统一、会话删除确认、模型配置编辑、产物下载/删除——直接决定「像不像一个做完的产品」。
3. **品牌色统一（A8）**：一次变量级替换 + 生成物调色板，视觉收益最大。
4. **文档与打包元数据（A9 A10）**：一次性对齐 README / 使用说明 / package.json / package.ps1 / 批处理自检。
5. **B 类**：按顺手程度分批，优先 B1（会话重命名/搜索）、B2（审计筛选）、B3（工具页文案这类用户直接看到的）。
6. **C 类**：按 M3 → M6 的既定顺序推进，不属返工。

---

## 八、修复记录（v0.3.6）

| 编号 | 状态 | 落点 |
|---|---|---|
| A1 删除会话残留 | ✅ 已修 | `api/sessions.py` 删除 `ToolArchive / Compaction` 与 `gov.budget / approvals / net_hosts` 前缀 KV |
| A2 同会话并发 | ✅ 已修 | `api/chat.py` 入口先占 `_ACTIVE`，重复发送返回 409「该会话正在生成中」 |
| A3 切会话弹窗串台 | ✅ 已修 | `ChatView.vue` `selectSession / newSession / removeSession` 清空暂停卡与压缩/存档弹窗；`budgetAsk` 记录 `sid`，`continueWithBudget / raiseBudgetAndContinue` 校验所属会话 |
| A4 画布逻辑 | ✅ 已修 | `CanvasView.vue` 节点序号按已有 `n<数字>` 最大值推进；`addEdge` 先判成环再改连线 |
| A5 产物下载/删除 | ✅ 已修 | `PreviewDrawer.vue` 加「下载原文件 / 删除」；`DELETE /api/artifacts/{id}` 删记录并删文件；预览/文件接口校验路径在授权目录或数据目录内 |
| A6 确认交互统一 | ✅ 已修 | 新增 `components/ConfirmDialog.vue` + `utils/confirm.js`，替换 4 处 `window.confirm` 与会话删除；画布双击节点改为聚焦属性面板标题输入框（去掉 `window.prompt`） |
| A7 模型配置 | ✅ 已修 | 设置页新增编辑弹窗（复用 `PUT /model-configs/{id}`）；`delete_config` 删除默认时自动提升同类型最早一条 |
| A8 品牌色统一 | ✅ 已修 | `styles.css` 浅色主色 `#9A6218` / 深色 `#E0B15E`，暖灰中性色与用户气泡、暖金头像；`core/artifacts.py` 调色板与 PPT/Word/Excel/PDF/图片/图表/预览 HTML 全部改暖金 |
| A9 文档与元数据 | ✅ 已修 | README 图标/目录/zip 体积/版本更新；`package.json`、`package-lock.json`、`package.ps1` 兜底版本 0.3.6；`package.ps1` 同步回写根目录 `使用说明.txt` |
| A10 安装自检 | ✅ 已修 | `一键安装.bat` 用 `importlib.util.find_spec` 逐项检查 22 个依赖，并打印缺失模块名 |
| B1 会话重命名/搜索/分页 | ✅ 已修 | 会话列表支持双击或按钮重命名、标题搜索；`GET /sessions/{id}/messages` 支持 `limit/before`，前端每次 200 条并可「加载更早的消息」 |
| B2 审计筛选 | ✅ 已修 | `AuditView.vue` 清单补齐 `remember / task_memory / plan_task / artifact`，去掉不写审计的 `web_search / http_request` |
| B3 工具页提示 | ✅ 已修 | 只有 `shell_exec` 显示「设置 → 命令执行」指引，其余工具只显示原因 |
| B4 接口校验 | ✅ 已修 | `/tools/{name}/run` 校验开关与阻塞状态；`test_config` 友好错误并脱敏 Key；`advance_run` 夹取 `step_index`；`cancel_run` 只对 `active` 生效 |
| B5 KB 检索缓存 | ✅ 已修 | `core/kb.py` 增加按 chunk id 缓存的分词结果，写入/删除文档时失效 |
| B6 预算重复实现 | ✅ 已修 | 统一为 `governance.budget_out`；删除 `session_usage` 的冗余分支与未使用的 `_samples_loaded` |
| B7 工作区预览 | ✅ 已修 | 删除未使用的 `blobToText`；objectURL 在切换/关闭/卸载时释放；文本预览 UTF-8 严格解码失败回退 GB18030；缩进改到首列 `td`；上传提示「单文件 ≤ 20MB」 |
| B8 设置页提示 | ✅ 已修 | `notify` 统一 5 秒自动消失 |
| B9 桌面壳 | ✅ 已修 | 窗口底色跟随系统深浅色；后端进程退出立即报告失败并带退出码，不再干等 30 秒 |
| B10 路径边界 | ✅ 已修 | SPA 回退改用 `Path.is_relative_to`；`show-item` 只允许应用根目录内的绝对路径 |
| B11 仓库测试 | ✅ 已修 | 新增 `tests/mock_llm.py` 与 `tests/smoke_test.py`（42 项断言，全部通过），README 增加「仓库自带测试」说明 |
| B12 未使用 pinia | ✅ 已修 | 移除 `main.js` 注册与 `package.json` / lock 中的 pinia 依赖 |

清理记录（v0.3.6）：删除各目录 `__pycache__`、`backend/data`（早期测试残留的数据目录）、24MB `electron-data` 缓存、空的 `packaging/` 目录与旧版 `releases/AgentTest-v0.3.5.zip`。
