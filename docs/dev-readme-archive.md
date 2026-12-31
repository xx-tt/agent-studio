# Agent 测试版（agent-studio）

本地桌面 AI Agent 工作台：**Electron 壳 + Vue 3 前端 + FastAPI / LangGraph 后端（sidecar）**。
对话、数据、工作区文件与产物全部保存在本机，不依赖云端；模型走 OpenAI 兼容接口（默认 DeepSeek 预设，可自由切换）。

![对话与工具调用](docs/screenshots/01-chat.png)

## 功能亮点

- **对话 + 工具调用**：SSE 流式输出，LangGraph ReAct 循环；23 个内置工具（文件读写、命令执行、Python 执行、联网搜索、无头浏览器、知识库检索、记忆与计划、交付物生成等），可在「工具」页单独开关。
- **本地工作区**：`data/workspace` 文件树浏览与预览；写文件、覆盖、危险命令执行前必须批准（四要素卡片），改动可撤销、操作有审计。
- **交付物**：Agent 可直接生成 Word / Excel / PPT / PDF 及图表、网页预览，存入产物列表，可预览、下载、删除。
- **上下文与成本治理**：上下文余量进度条与明细、自动 / 手动压缩（原文可回看）、复杂度分析、耗时估算、token 用量 / 速率 / 会话预算、省 token 模式。
- **知识库**：上传文档切块入库，BM25 关键词检索并强制标注来源。
- **工作流 + 技能**：步骤式工作流（`{参数=默认值}` 模板，一键运行）；提示词技能与可执行 Python 技能（保存即注册为工具 `skill_<slug>`，隔离子进程执行）；对话里「存为工作流」可用循环式 AI 构建器（明确任务 → 思考 → 调工具 → 校验 → 修正，最多 4 轮）自动归纳步骤，必要时新建技能并随工作流入库。
- **画布与审计**：节点拖拽、连线编排保存为工作流；工具调用、改动记录、审批留痕可查。
- **外观**：暖金主色 + 暖灰中性色，浅色 / 深色两套主题。

## 界面截图

| AI 构建工作流 | 技能库 |
|---|---|
| ![AI 构建工作流](docs/screenshots/03-workflow-build.png) | ![技能库](docs/screenshots/04-skills.png) |

| 工作流 | 深色主题 |
|---|---|
| ![工作流](docs/screenshots/05-workflows.png) | ![深色主题](docs/screenshots/02-chat-dark.png) |

## 当前进度

| 阶段 | 状态 | 内容 |
|---|---|---|
| M0 骨架 | ✅ 完成 | 后端 `/api/health`、SQLite、会话、模型配置、SSE；前端对话页 + 设置页；Electron 壳（spawn 后端、健康检查、退出回收） |
| M1 对话主链路 | ✅ 完成 | 多轮上下文、SSE 流式输出、模型网关（OpenAI 兼容，可配多家） |
| M2 工具调用 | ✅ 完成 | LangGraph ReAct（agent ↔ tools）；内置 web_search（必应中国，360 降级）/ calculator / python_exec / http_request；工具开关存库；对话里展示工具调用卡片 |
| v0.2 本地 Agent | ✅ 完成 | 文件 / 命令 / 记忆 / 计划 / 无头浏览器 / 交付物生成与预览 / 工作流 / 知识库 / 画布 / 审计（见下文「本地 Agent 能力」） |
| v0.3 上下文与执行治理 | ✅ 完成 | 上下文余量进度条与明细、自动/手动压缩（原文存档可回看）、复杂度分析、耗时估算与校准、执行前批准四要素 + 会话级记住、token 消耗/速率/会话预算、省 token 模式（见下文「上下文、成本与执行节奏治理」） |
| M3 RAG | 🟡 部分 | 已做本地切块 + 关键词检索（BM25）+ 强制引用来源；**未做** embedding 向量检索与 Chroma（`chroma/` 目录预留） |
| M4 工作流引擎 | 🟢 基本完成 | 步骤式工作流（参数模板 + 默认值、一键运行、步骤上下文与衔接要求）+ **技能库**（提示词技能 / 可执行 Python 技能注册为工具）+ 对话「存为工作流」的**循环式 AI 构建器**（明确任务 → 思考 → 调工具 → 校验 → 修正，最多 4 轮）；**未做**任意分支 DSL → LangGraph 编译 |
| M5 画布 | 🟡 部分 | 已做节点拖拽 / 连线编排并保存为工作流步骤；**未做**条件分支、loop 等复杂图 |
| M6 打包 | 🟡 部分 | 已做**便携目录 + 一键安装 + 发布 zip**（`D:\AgentTest` 内自包含：项目、数据、下载、发布包；桌面 / 开始菜单快捷方式）；**未做** PyInstaller onedir + electron-builder 的 setup.exe |

## 目录（安装位置：`D:\AgentTest`）

```
D:\AgentTest\
  backend\      FastAPI 后端（server.py 是 sidecar 入口；app/ 是应用代码；.venv 为 Python 依赖）
  frontend\     Vue 3 + Vite 前端（构建产物 dist/ 由后端托管）
  desktop\      Electron 壳（main.js / preload.js；node_modules 内含 Electron）
  docs\         设计文档 agent-platform-design.md、上下文压缩 context-compression.md、GitHub 调研 github-research.md、完整度审计 completeness-audit.md、图标方案 icon-concepts\、界面截图 screenshots\
  scripts\      make-shortcuts.ps1（建快捷方式）、package.ps1（打发布包）
  tests\        仓库自带的接口冒烟与 mock 端到端测试（python tests\smoke_test.py 等，见下文「测试」）
  data\         运行数据：app.db、workspace\、uploads\、chroma\、models\、backups\、logs\、tmp\、secret.key
  downloads\    应用内「下载」与浏览器下载的落盘目录
  electron-data\ Electron 自身用户数据（Chromium 缓存、localStorage、偏好、会话状态）
  releases\     打包产物（AgentTest-v0.4.0.zip 等）
  一键安装.bat / 启动Agent.bat / 打包发布.bat
```

**便携原则**：项目与 Agent 产生的一切（数据库、工作区文件、上传、备份、日志、临时脚本、下载、发布包，以及 Electron 自身的缓存 / localStorage / 偏好）都在 `D:\AgentTest` 内，不写 `%APPDATA%`，也不写任何 IDE 工作区。桌面壳把 `AGENT_DATA_DIR` 指到 `D:\AgentTest\data`，并用 `session.setDownloadPath` 把下载目录固定到 `D:\AgentTest\downloads`；在 app ready 之前 `app.setPath('userData' / 'sessionData')` 指向 `D:\AgentTest\electron-data`，所以 `%APPDATA%\agent-studio-desktop` 也不会再生成；后端 `Settings.data_dir` 默认也解析为「项目根/data」；`python_exec` 的临时脚本落在 `data\tmp` 并在结束后清理。

## 一键安装 / 快捷方式

- **一键安装（v0.3.3 更新）**：双击 `一键安装.bat`。安装目录：电脑有 D 盘时装到 `D:\AgentTest`（与说明一致），没有 D 盘时就在解压目录就地安装；随后自动检查/补齐 Python 依赖（`backend\.venv`，逐项检查 22 个运行依赖并列出缺失的模块名）、Electron（`desktop\node_modules`）、前端构建（`frontend\dist`），必要时把旧的 `%APPDATA%\agent-studio\data` 迁移进来，创建快捷方式并启动。可加参数 `--no-start` 只安装不启动；pip 失败会自动用清华源重试一次，Electron 默认走 npmmirror 镜像（没设 `ELECTRON_MIRROR` 时），镜像没拿到再回退官方源。
- **快捷方式**：`桌面\Agent 测试版.lnk`、`开始菜单\Agent 测试版.lnk`、`D:\AgentTest\启动 Agent 测试版.lnk`；目标是 `desktop\node_modules\electron\dist\electron.exe "D:\AgentTest\desktop"`，工作目录 `desktop\`，图标 `desktop\assets\icon.ico`。也可直接双击 `启动Agent.bat`。
- **打包发布**：双击 `打包发布.bat` → 生成 `releases\AgentTest-v<version>.zip`（版本号取自 `backend/app/core/config.py`，当前 0.4.0；源码 + 构建产物 + 安装脚本 + 文档，不含 `.venv`/`node_modules`/`data`/`downloads`/`electron-data`/`releases`，约 1.2 MB）。对方解压后双击 `一键安装.bat`：目标机需要 Windows 10/11 64 位、Python 3.10–3.13、Node.js 18+，首次安装需联网（pip 约 300 MB + Electron 约 270 MB，几分钟到十几分钟）；包里不含 API Key 与任何对话数据。压缩包内附 `使用说明.txt` 写明上述要求与卸载方式。

## 开发运行

### 1. 后端

```bash
cd backend
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python server.py --port 8000
```

开发时默认数据目录就是 `D:\AgentTest\data`（项目根下的 `data/`）；临时想换位置可用环境变量 `AGENT_DATA_DIR` 覆盖。

### 2. 前端

```bash
cd frontend
npm install
npm run build      # 产出 dist/，后端启动时会自动托管
# 或者单独开发：npm run dev（5173，/api 代理到 8000）
```

### 3. Electron 壳

```bash
cd desktop
npm install
npm start          # 自动起 backend/server.py（空闲端口）并打开窗口
```

> 若终端里设置了 `ELECTRON_RUN_AS_NODE=1`（本机沙箱终端默认如此），Electron 会退化成纯 Node 模式并报 `app.requestSingleInstanceLock` 未定义，用 `env -u ELECTRON_RUN_AS_NODE npm start` 即可。

## 使用

打开窗口 → **设置** → 添加模型供应商（例：Base URL `https://api.deepseek.com/v1`、模型名 `deepseek-chat`、填自己的 API Key）→ 保存后可点「测试」→ 去**对话**开始聊。

- API Key 用 Fernet 加密存在本地 SQLite，接口只返回掩码（`sk-****cdef`）。
- 桌面端数据全部在 `D:\AgentTest\data\`（`app.db` / `workspace/` / `uploads/` / `chroma/` / `models/` / `logs/` / `backups/` / `tmp/` / `secret.key`）；应用内下载在 `D:\AgentTest\downloads\`；Electron 自身的缓存与偏好（原 `%APPDATA%\agent-studio-desktop\`）也固定在 `D:\AgentTest\electron-data\`；不再使用 `%APPDATA%` 下的任何目录。

## 界面（前端打磨）

- 主题：默认跟随系统，左下角按钮可切浅色 / 深色，选择存 `localStorage`（`agent-theme`）；所有颜色走 CSS 变量（`frontend/src/styles.css`）。
- 对话页：Markdown 渲染（`marked` + `DOMPurify` 净化）、代码块语法高亮（`highlight.js/lib/common`，自研浅/深两套调色）与代码块内「复制」、消息脚注（耗时 / 工具步数 / tokens，悬停显示输入与输出明细）、复制 / 纯文本 / 引用三种气泡操作、会话时间标签、欢迎页快捷提问、输入框自增高、外链用系统浏览器打开（Electron `shell.openExternal`）。
- 动效（克制风格，全部遵循系统 `prefers-reduced-motion`）：
  - **思考状态**：模型未出字时显示自绘轨道弧（旋转）+ 菱形核心（呼吸）+ 文案轮播（正在理解问题 → 正在规划接下来的步骤 / 阅读工具结果 → 整理思路 → 组织回答）+ 计时；出字即收起，工具返回后再次出现。顶部状态栏同步显示当前阶段。
  - **工具调用**：执行中卡片有从左到右的柔光扫过，左侧工具图标各自动作（搜索左右扫 / 计算器轻晃 / 代码明暗闪 / HTTP 球体经线翻转），状态文字带三点跳动，完成时对勾描边画出。
  - 新消息淡入上滑；**流式渐显**：模型输出的每个分片先进入缓冲，再以约 32ms 一帧的节奏逐步显现（基线约 60 字/秒，积压越多越快；流结束后约 10–16 帧内平滑收尾），生成中气泡带柔和主色描边、末尾带闪烁光标，不再整段突然跳出；仅在贴近底部时自动跟随，离开底部会显示居中的「回到最新」胶囊按钮，收尾时平滑回到底部。
- **全站复制 / 操作按钮（v0.3 精进）**：统一 `CopyButton` 组件（`components/CopyButton.vue`，`utils/clipboard.js` 负责剪贴板兜底）与 `.act-btn` 图标按钮 —— 用户与 AI 消息操作条（复制 / 纯文本 / 引用 / 存为工作流）、Markdown 代码块「复制」、工具结果里所有文本块（文件内容、stdout / stderr、网页文本、命令原文、原始输出、展开的存档原文、路径与链接）、来源片段、压缩摘要、原文存档弹窗、工作区文件预览、知识库命中片段、审计详情、产物抽屉路径都带图标按钮，点击后变为对勾 +「已复制」并在约 1.5s 后恢复；悬停 / 按压 / 键盘焦点都有明确反馈。
- **面板宽度自由调节（v0.3 增补）**：拖住分隔线上的小握柄即可实时调宽，四处面板各自独立记忆（`localStorage` 键前缀 `agent-layout:`），下次打开自动恢复：
  - 左侧导航栏：176–340px（默认 224，双击恢复）；
  - 对话页会话列表：180–420px（默认 248）；
  - 对话页右侧任务面板：300–760px（默认 340，上限随窗口自适应，约窗口宽的 62%）；
  - 画布页右侧属性栏：240–560px（默认 300）。
  - 交互细节：拖动时全局列宽光标、禁止误选文字、握柄放大并高亮为主色；悬停/聚焦握柄出现主色柔光竖线；支持键盘（聚焦后 `←` / `→` 每次 12px，`Shift` 40px，`Enter` / `Home` 恢复默认）与双击复位；窄屏（导航/会话 <900px、画布 <1100px）自动退回原有紧凑布局并隐藏拖柄；`localStorage` 里的异常值会被夹紧到合法区间，不会出现面板消失。
- **停止生成**：生成中发送键变为停止键；后端 `POST /api/sessions/{id}/stop` 置取消信号，流在下一个分片收尾并把已生成内容落库（`meta.stopped=true`），前端脚注标注「已停止」，未及返回的工具卡片标为「已中断」。
- 设置页：内置 6 个供应商预设（DeepSeek / 通义千问 / 智谱 GLM / Kimi / OpenAI / 硅基流动），点一下自动填 Base URL 与模型名。
- **用户消息：右对齐的中性色弱化卡片（v0.3 精进）**：用户输入不再使用蓝色气泡，也不同于页面底色 —— 改为**右对齐的暖灰卡片**（浅色 `#ECE9E3` 底 + `#DDD8CE` 细边 + 15px 圆角、9×13 内边距、14px 正文 `#35302A`；深色 `#262229` 底 + `#363038` 边 + `#E6DFD5` 字），与 AI 的白色气泡拉开但不用任何强调色，视觉权重仍低于 AI 输出；卡片右侧保留 22px 的「你」小标签（中性色，与左侧 AI 的「A」头像对称）。超过 2 行时默认折叠为 2 行 + 省略号（按实际渲染行数 `scrollHeight` 判断），显示「已折叠 · 共 N 字」与「展开 / 收起」按钮（`aria-expanded` / `aria-label`、折叠态 `title` 悬停可看全文；短消息不出现展开按钮）。折叠只做显隐、无花哨动画。两侧消息下方都有常驻可见的带图标小按钮：用户消息为「复制 / 引用」，AI 消息为「复制 / 纯文本 / 引用 / 存为工作流」（引用把原文以 `> ` 前缀追加进输入框；用户消息引用为纯文本、不经 markdown 渲染；复制后按钮变绿显示对勾 +「已复制」）。
- **治理 UI（v0.3.3）**：输入框上方是一条低存在感的上下文细线（透明底、无边框、高 20px、3px 细轨道），常态只在条的右端显示百分比「上下文 2.4%」，整条是悬停热区，`title` 给出完整数字与口径「上下文占用约 3.1k / 128.0k token（2.4%）；窗口上限 128.0k 按模型名匹配估算，可在「设置」手动填写真实值；token 用量按字符本地估算（模型尚未返回 usage）。点击查看明细」；只有达到警戒线（≥80% 变黄、≥95% 变红并展开「已用 / 窗口 · 百分比」与「上下文即将用尽，建议新开会话或压缩」一行，带立即压缩 / 新开会话）才在条上显示数字。右端是**向下箭头**，点击后向下展开明细面板（「上下文明细」+ 立即压缩 + 关闭按钮，四段分项为 系统提示 / 早期摘要 / 近期对话 / 当前输入，箭头翻转为向上），面板底部一行说明估算口径、窗口估算、阈值与省 token（`明细为本地估算（按字符折算）… · 窗口 128.0k 按模型名估算，可在「设置」修改 · 达到 80% 或历史超过 12.0k token 自动压缩并变黄，95% 变红`，阈值相同时合并）；输入框下方为一行两项的「复杂度：发送后判断 · 累计 210 token（估算）」（复杂度只在发送后显示结论，省 token 模式、预算与速率告警按需追加），底部一句话提示「内容由模型生成，请核实重要信息 · 写操作会先确认 · 数据仅保存在本机」；计划执行中显示「已完成 1/3 步 · 当前步骤 · 已用 / 预计（估算）」进度条；每条 AI 回复下方可展开「本次 X token（估算）· 累计 Y token」；单步超时出现行内面板（继续等待 / 跳过 / 中止）；任务抽屉新增「消耗与预算」「压缩记录」「已记住的批准」，压缩记录区分两类——「对话摘要：压缩 N 条早期消息，节省约 X token（估算）」与「工具输出归档：归档 N 条旧消息里的工具输出（原文可回看）」，不再显示归档的「节省」；预算用尽弹出暂停卡片（继续本次 / 提高预算 / 停止）；压缩提示可点开看「压缩了什么、原文在哪」并查看原文存根，弹窗说明「只有摘要会减少模型上下文，节省数为本地估算；工具输出归档只减小本地存储，可随时回看原文」；设置页新增「上下文与成本治理」卡（窗口、自动压缩阈值、单步超时、省 token 模式、三个显示开关、耗时校准系数与样本数）。
- **技能库 + 工作流构建循环（v0.4.0）**：新增 `skills` 表与「技能」页（`api/skills.py`、`core/skills.py`、`SkillsView.vue`）。**提示词技能**是带 `{参数}` 的步骤做法模板，工作流步骤在 `steps_meta` 里引用后，运行时把该做法展开进这一步的提示；**可执行技能**是 `def run(args: dict)` 的 Python 源码，保存或启用后自动注册成 Agent 工具 `skill_<slug>`（对话与工作流里都能直接调用），每次执行在隔离子进程里带 20 秒超时与输出截断，保存时静态拦截 `subprocess / os.system / os.remove / shutil.rmtree / socket / ctypes` 等写法，技能页可填参试运行。对话页「存为工作流」新增「AI 构建工作流」：`POST /api/workflows/build`（SSE）驱动 `core/wf_builder.py` 的循环——先收集任务档案（用户诉求、助手结论、计划、产物、改动文件、工具登记），再由模型按「思考 → 调一个工具 → 看结果 → 再思考」推进，可用动作 `search_messages / read_messages / list_artifacts / list_skills / list_tools / draft_skill / draft_workflow / validate_workflow / finish`；`draft_skill` 暂存新技能（代码技能有默认参数时自动试跑，失败把报错交回模型改），`draft_workflow` 自动校验（步数 2–10、空话与重复步骤、占位符与 params 一致、技能与工具真实存在且是否开启），有错回到循环修正，最多 4 轮，全部通过后 `finish`；弹窗流式显示阶段 / 思考 / 调用 / 结果 / 校验 / 新技能日志并可中途停止，完成后填入草稿，保存时把新技能随工作流一并入库（`new_skills`）并在工作流卡片上显示技能标签。模型未配置时回退到规则草稿。`tests/smoke_test.py` 扩到 63 项。
- **全线修补与暖金主题统一（v0.3.6）**：按 `docs/completeness-audit.md` 把审计出的 A 类 10 条与 B 类 12 条全部修完——删除会话时一并清掉工具原文存档 / 压缩记录 / 预算与批准记忆 KV；同一会话并发发送返回 409 并先占位再开流；切换会话清空预算暂停卡 / 压缩与存档弹窗并校验提问所属会话；画布节点 id 按最大编号推进、成环判断提前到改连线之前；产物抽屉支持「下载原文件」与「删除」（同时删磁盘文件），后端补 `DELETE /api/artifacts/{id}` 并校验产物路径在授权目录内；全站统一自绘确认弹窗（删除会话、知识库文档、工作流、模型配置、撤销全部改动都走 `ConfirmDialog`，画布双击节点改为聚焦右侧标题输入框）；设置页可编辑模型配置、删除默认配置自动提升同类型最早一条；**界面主色由蓝色改为暖金 / 琥珀（浅色 `#9A6218`、深色 `#E0B15E`），用户气泡改暖灰，生成的 PPT / Word / Excel / PDF / 图片 / 图表 / 预览 HTML 同步换成暖金调色板**；会话支持双击重命名与标题搜索、长会话分页加载（每次 200 条，可「加载更早的消息」）；审计筛选补齐 `remember / task_memory / plan_task / artifact` 并去掉不产生审计的项；工具页按工具给出准确的「未生效」指引；`/api/tools/{name}/run` 校验开关；模型测试错误改为友好提示且不泄露 Key；知识库检索增加分词缓存；工作区文本预览支持 GBK 回退、修复缩进与 objectURL 泄漏；桌面壳深色跟随系统底色、后端早退立即报错、`show-item` 限制在应用目录内；去掉未使用的 pinia；README / 使用说明 / package.json / 打包脚本版本号与图标描述全部对齐 0.3.6；新增 `tests/` 自带冒烟与 mock 端到端测试。
- **工作流加固（v0.3.6）**：对话页「存为工作流」新增「根据本次对话生成草稿」——`POST /api/workflows/draft` 把最近对话整理成 `name / description / params / steps` 严格 JSON（模型不可用时按用户指令规则兜底，空对话 400）；模板支持 `{参数名=默认值}`，创建工作流时自动从步骤补全参数清单并返回 `param_defaults`，运行时缺必填参数直接 400、留空有默认值的自动兜底；多步运行给每一步套上上下文抬头（`第 k/n 步`、整体目标、常用工具、本步任务）与执行要求（第一步产出供下一步沿用 / 中间步只做本步并给 1–3 句产出说明 / 最后一步给整体结论与交付物）；对话页自动运行在预算暂停、手动停止、报错时停在当前步不再跳过，补足预算后从暂停步继续推进，横幅显示当前步摘要；工作流编辑 / 运行弹窗补充默认值说明与预览。`tests/smoke_test.py` 扩充到 49 项断言（含草稿归纳、默认值、上下文包装、缺参拒绝、空对话拒绝）。
- **应用图标改为黑金星芒（v0.3.5）**：软件图标（桌面快捷方式 / 任务栏 / 窗口 / 网页 favicon / 侧栏品牌位）由原来的蓝色三角回环换成暖黑圆角底 + 金色四角主星 + 右上 / 左下两颗伴星的「星芒」造型：底色 `#2c2431 → #16121c → #09070f` 斜向三段渐变并带一圈极淡的金色辉光，主星是四段二次贝塞尔（控制点略越过中心形成细腰）配香槟金渐变与金色柔光，左上角一条金边收口；相对初版丢掉整圈虚线与散点，只留主星加一明一暗两颗伴星。`desktop/assets/icon.svg` 用 `desktop/scripts/build-icons.js` 重新生成 16–512px PNG 与多尺寸 `icon.ico`，`frontend/public/favicon.svg` 与 `frontend/src/components/BrandMark.vue` 共用同一几何；侧栏品牌位带三段轻动效（主星 5.2s 呼吸、核心高光同周期明暗、两颗伴星 3.8s 错峰闪烁，`prefers-reduced-motion` 下关闭）。选型过程见 `docs/icon-concepts/v2/`（五套暖色方案）与 `docs/icon-concepts/v3/`（黑金三版简化稿，定稿 V2）。
- **图标与动效圆润化（v0.3.4）**：自绘图标补到 45 个并整组重画——浏览器五工具各有专属图标（窗口 / 指针 / 键盘 / 图片 / 正文文档），交付物按类型区分（投影幕 = pptx 或演示、文档 + 文字行 = docx、表格网格 = xlsx、文档 + 标签条 = pdf、图片、包裹 = create_artifact），知识库改为摊开的书、设置改为三条滑轨 + 圆拨钮、移动改为小方块 + 箭头、引用改为圆头引号；动效统一两档缓动（`--ease-soft` 柔顺收尾 / `--ease-spring` 轻回弹）：侧栏图标 hover 放大回弹、激活色条从中间长出，主题切换图标旋转缩放淡入淡出，发送箭头 hover 前滑 / 按下回缩，复制变对勾轻弹一下并保留描边绘制，思考球改为圆弧慢转 + 圆角菱形呼吸（2.2s 圆滑曲线），工具卡片执行时各工具图标做专属小动作（搜索左右扫、计算器轻晃、代码明暗呼吸、地球自转、指针点按、笔与包裹轻摆、移动图标滑行、删除上下轻点、其余轻呼吸）并保留柔光扫过，折叠箭头圆润翻转，弹窗与 toast 缓动；同时补齐几处「半成品」：审计 / 画布 / 设置的下拉框换统一自绘圆角外框 + 细箭头（不再露出系统原生下拉）、复选框换成圆角自绘对勾（深浅色一致）、知识库与工作区真正支持拖拽上传（拖入时高亮并切换提示文案，松开即上传，工作区仍写入当前目录并记审计）、工具页每条工具前加图标瓦片（开启时主色高亮，共 23 个）、画布空态改成图标 + 标题 + 说明 + 「新建工作流」按钮、工具栏按钮补齐图标、会话删除从「×」字符换成矢量关闭图标。
- 知识库 / 工作流 / 画布 / 工作区 / 审计已是可用页面（v0.2），见下文。
- 图标全部自研，不引用任何第三方图标库：
  - 应用标识（`desktop/assets/icon.svg`）＝ 暖黑圆角底 + 香槟金四角主星（四段二次贝塞尔细腰）+ 两颗伴星；由 `desktop/scripts/build-icons.js` 生成 `icon-64/128/256/512.png`、`icon.png` 与多尺寸 `icon.ico`（ICO 内为 16/24/32/48/64/128/256 的 PNG 条目），同名几何在 `frontend/src/components/BrandMark.vue` 里复用为侧栏标识与欢迎页标识，`frontend/public/favicon.svg` 是它的拷贝。
  - 界面线性图标在 `frontend/src/components/AppIcon.vue`，导航项、太阳月亮、发送箭头、复制（双页）、引用（引号）、对勾等都用基础几何手写。
  - Electron 主进程调用 `Menu.setApplicationMenu(null)` 去掉了系统默认的 File / Edit / View 菜单栏；编辑快捷键（Ctrl+C/V/X/A/Z/Y、Shift+Insert、Ctrl+Shift+Z）由 `bindEditingShortcuts()` 用 `before-input-event` 转发给页面，开发模式下额外保留 F12 / Ctrl+Shift+I / F5。

## 仓库自带测试

`tests/` 里放了两份不依赖真实 API Key、不联网的测试，用后端虚拟环境的 Python 直接运行：

```bash
backend\.venv\Scripts\python.exe tests\smoke_test.py
```

- `tests/mock_llm.py`：脚本化 OpenAI 兼容 mock 模型服务（按用户消息里的关键词决定回复纯文本还是发起工具调用），`smoke_test.py` 会自动在随机端口拉起它。
- `tests/smoke_test.py`：在临时数据目录里拉起真实后端（随机端口），覆盖健康检查、会话新建 / 重命名 / 消息分页、流式对话、同会话并发 409、写文件审批（approval → approve → 落盘 → 审计 → 撤销）、产物生成 / 预览 / 删除、工具开关与试跑、模型配置增删改 / 默认兜底 / 友好报错、工作流运行 / `step_index` 夹取 / 取消幂等 / 草稿归纳（模型与兜底）/ 参数默认值 / 步骤上下文包装 / 缺参拒绝、**技能库（新建代码 / 提示词技能、代码技能注册为 `skill_<slug>` 工具并试跑、危险代码拦截）、工作流构建循环 SSE（思考 / 回查对话 / 新建技能 / 校验失败 → 修正 → 通过）、保存工作流时连同新技能入库、运行时展开提示词技能做法**、知识库上传检索删除与越界拒绝、shell 白名单校验、会话删除清理，共 63 项断言；结束后自动停进程并删临时目录。
- 界面级回归（Playwright + Edge，需要本机有 Edge）目前保留在开发时的临时脚本里，未随仓库分发；每次改动前端后至少跑一遍 `npm run build` 与 `smoke_test.py`。

## 提示词工程（系统提示词）

集中在 `backend/app/agent/prompts.py`，入口 `build_system_prompt(tool_names, *, model, vendor, today, workspace_root, has_kb)`，`react.system_prompt()` 只是转发；`chat.py` 每次请求都会把**当前模型名**与**供应方**（`detect_vendor` 按 base_url / 模型名里的关键词识别 DeepSeek、通义千问、智谱、Kimi、硅基流动、OpenAI、本地端点）、工作区根目录、是否有知识库一起传进去，并追加会话工作记忆 / 计划块、长期记忆块、知识库检索片段。提示词分 8 段：

1. **身份**：`Agent 测试版` 桌面应用里的 AI Agent，Electron + Vue 3 + FastAPI / LangGraph 的个人项目，当前由「供应方 + 模型名」驱动；
2. **来历问答**：被问「你是什么模型 / 谁做的」时按注入的真实模型名回答，不冒充其他产品、不编造版本号与训练细节；
3. **运行环境**：当天日期、数据只存本机、当前**实际开启**的工具清单（逐个写了用途）、工作区路径、知识库是否有文档；没开的工具明确说不能调；
4. **Agent 循环**：思考 → 调工具 → 看结果 → 再思考；何时调 / 何时不调、同参数不重试、报错要如实说并换路子、不编造工具输出、最终回复不暴露 JSON 与内部格式；
5. **文件与命令**：只用文件工具改工作区文件（不要用 python_exec 绕过确认）、覆盖/删除/移动先经确认、命令必须遵守白名单且危险命令会被拒绝；
6. **计划、记忆与浏览器**：复杂任务先 `plan_task` 出可编辑计划、失败用 `update_plan(revise=...)` 换方案、显式偏好用 `remember`、浏览器只用独立会话并说明它需要登录态时做不到；
7. **回答风格**：中文、结论先行、引用附链接（知识库片段用 `[n]` 标注）、不确定要标明、不写空话；
8. **产品方向**：本地优先的个人 Agent 工作台；未开放能力如实说「还在规划/开发中」。

验证：`detect_vendor` 对 6 家预设与本地端点识别正确；用脚本化 mock 服务做端到端验证（v0.2 54 项 + v0.3 治理 56 项，共 112 项断言全部通过）：验收任务「读 sales.xlsx → 按区域汇总 → 生成带图表的 pptx → 预览」、覆盖确认/拒绝、计划编辑与失败换方案、命令编辑与危险命令拒绝、长期记忆注入与删除、知识库引用、长对话压缩、工作流参数渲染、路径穿越拒绝；以及上下文快照与明细、复杂度三档、预算暂停 + 继续 + 不落库、批准四要素 / 会话级记住 / 高风险不可记住 / 联网新域名、同轮去重、计划耗时估算与回填校准、慢步骤跳过、自动压缩（工具输出归档 + 阶段摘要）与手动压缩、原文回看、超长输出截断、省 token 模式、显示开关可关。UI 交互断言（Playwright + Edge）全部通过：预算暂停/继续、高风险无「记住」、拒绝、慢步骤继续等 9 项，用户消息右对齐 + 两侧「复制 / 引用」按钮 + 折叠展开 + 剪贴板内容等 15 项，以及界面精进 27 项（用户卡片底色/边框/字号与背景区分、操作按钮带图标、用户/AI/代码块/工具结果复制按钮与「已复制」反馈及剪贴板内容、流式渐显 20+ 个中间帧且单调增长、深色模式、7 个其它页面冒烟）；截图回归控制台 0 错误。

## 工具（M2）

- 在「工具」页开关内置工具，开关保存在 `app_settings` 表；对话时只把开启的工具交给模型。
- 内置：`web_search`（cn.bing.com 解析，失败降级 so.com）、`calculator`（AST 安全求值）、`python_exec`（隔离子进程，默认 10s 超时）、`http_request`（拒绝内网/本机地址，手动跟随重定向，正文截断）。
- SSE 事件：`token`（文本）、`tool_call`（id/name/args）、`tool_result`（id/name/output/error/duration_ms）、`done`（`message` 含 `duration_ms` / `usage` / `stopped`）、`error`；助手消息的 `meta` 里存了 `tool_calls`、`duration_ms`、`usage`、`stopped`，历史消息会回放工具卡片与耗时用量。
- token 用量来自模型流式返回的 usage（`ChatOpenAI(stream_usage=True)`），多轮工具调用会累加；供应方不返回 usage 时脚注里不显示 token 数。
- 不配模型也能验证工具：`POST /api/tools/{name}/run`，body `{"args": {...}}`（例：`{"args":{"expression":"(1+2)*3"}}`）。
- 依赖：`langgraph>=1.0`、`beautifulsoup4>=4.12`（见 `docs/github-research.md` 的选型依据）。

## 本地 Agent 能力（v0.2）

### 工具清单（共 23 个，均可在「工具」页单独开关）

| 分类 | 工具 | 说明 |
|---|---|---|
| 文件 | `fs_list` `fs_read` `fs_search` `fs_write*` `fs_delete*` `fs_move*` | 只能访问工作区及额外授权目录；`fs_read` 支持 xlsx/docx/pptx/pdf 文本抽取；覆盖/追加前展示 unified diff；删除目录需 `recursive=true`（删除前 zip 备份） |
| 开发 | `python_exec` `shell_exec*`（默认关闭） | `python_exec` 在工作区根目录运行、超时 20s，检测到写文件意图（open 写模式 / to_excel / os.remove / shutil / subprocess 等）时先弹批准卡片；`shell_exec` 需在「设置 → 命令执行」打开总开关 + 命令白名单，每次执行前弹卡片可编辑命令，危险命令（rm -rf / format / 改注册表 / 关机 / 管道重定向串联等）直接拒绝 |
| 搜索/网络 | `web_search` `kb_search` `http_request` `browser_open` `browser_click` `browser_type` `browser_screenshot` `browser_extract`（浏览器五工具默认关闭） | 浏览器五工具用 Playwright + 系统 Edge 的独立持久会话（`data/browser_profile`，不碰用户真实浏览器 profile）；拆成独立工具后模型按 open → extract（分页）→ click/type → screenshot 逐步调用，打开新域名与新建截图先批准 |
| 记忆/计划 | `remember` `recall` `task_memory` `plan_task*` `update_plan` | 长期记忆落库并注入系统提示；会话工作记忆记目标 / 步骤 / 产物；`plan_task` 的步骤计划可编辑确认，`update_plan(status=failed, revise=[...])` 换方案 |
| 交付物 | `create_artifact*` | 生成 pptx（原生图表）/ docx / xlsx / pdf（中文）/ 图片到工作区；落库 `artifacts` 并在界面抽屉内嵌预览（pptx/docx/xlsx 为自绘 HTML 预览，pdf/图片用原文件） |

带 `*` 的为有副作用工具，写操作前一律弹确认卡，写前备份到 `data/backups`，记 `file_changes` 可单条撤销或整会话撤销。所有工具调用返回统一信封 `{ok, summary, data, truncated, error, code}`（成功 `ok=true, error=""`，失败 `ok=false` 且 `error` 与 `code` 非空，不返回裸异常堆栈），记 `audit_logs`，界面「审计」页可按工具筛选查看并撤销。

### 页面

- **对话**：工具卡片展示结构化结果（目录表、读取摘要、搜索命中、计划卡片、命令 stdout/stderr、产物预览卡 + 一键撤销）；审批卡片（文件 diff / 可编辑命令 / 可增删步骤的计划）；右上角「任务」抽屉显示目标、计划进度、产物、改动、最近步骤、上下文摘要；「存为工作流」与工作流运行横幅（自动逐步发送）。
- **工作区**：配置工作区根目录与额外授权目录、浏览文件、文本/图片/PDF 预览、下载、上传（写入也记审计可撤销）、加入知识库、撤销改动。
- **知识库**：上传或从工作区导入文档（≤30MB），本地解析切块 + BM25 检索测试；对话时命中片段注入系统提示并强制 `[n]` 引用。
- **工作流**：增删改步骤式工作流（`{参数}` / `{参数=默认值}` 模板），填参运行后跳转对话自动执行；可从对话「存为工作流」，也可点「根据本次对话生成草稿」让 AI 从整段对话归纳出 3–6 步流程与参数（模型不可用时按对话里的用户指令自动兜底）。新增「AI 构建工作流」循环构建器（流式日志、可停止、最多 4 轮校验修正，必要时新建提示词 / 可执行技能并随工作流一并入库）；卡片上显示每步引用的技能标签。多步运行时会为每一步注入上下文抬头（第 k/n 步、整体目标、本步任务、常用工具），第一步要求产出可被下一步沿用、中间步要求仅做本步并给出 1–3 句产出说明、最后一步要求给整体结论与交付物清单；运行横幅显示当前步摘要，预算暂停 / 手动停止 / 报错时都会停在当前步而不是跳过，补足预算或点「继续运行」从当前步接着走。
- **技能**：管理提示词技能（步骤做法模板）与可执行技能（`def run(args)` → 工具 `skill_<slug>`），支持新建 / 编辑 / 删除、填参试运行并查看结果与回溯报错；停用后工具立即下线。
- **画布**：节点 = 步骤，拖动节点、从右侧端口拖到另一节点连线（自动防成环），保存后按连线顺序写回工作流步骤，同时把节点坐标与连线存进 `graph`。
- **审计**：调用日志（成功/失败、摘要、JSON 详情）+ 文件改动列表与撤销。
- **设置**：模型供应商 + 工作区授权目录 + 命令执行开关与白名单 + 长期记忆查看/删除。

### 关键接口

- `GET/PUT /api/workspace/config`、`GET /api/workspace/list|file`、`POST /api/workspace/upload`
- `GET /api/audit`、`GET /api/changes`、`POST /api/changes/{id}/rollback`、`POST /api/sessions/{id}/rollback`
- `GET /api/sessions/{id}/memory`、`GET/POST/DELETE /api/memories`
- `POST /api/approvals/{id}`（`{decision, edited?}`）
- `GET/PUT /api/shell-config`
- `GET /api/artifacts`、`GET /api/artifacts/{id}/preview|file`
- `GET/POST/PUT/DELETE /api/workflows`、`POST /api/workflows/{id}/run`、`POST /api/workflow-runs/{run_id}/advance|cancel`、`GET /api/sessions/{sid}/workflow-run`
- `GET /api/kb/documents`、`POST /api/kb/documents/upload|from-workspace`、`POST /api/kb/search`、`DELETE /api/kb/documents/{id}`

### 已知边界

- 检索是 BM25 关键词（中文按双字切分），不是向量语义检索；模型仍可能判断片段不相关而不引用。
- 工作流 / 画布只支持线性链式步骤，没有条件分支与并行；工作流每步就是一条发给 Agent 的消息（多步时会自动套上步骤上下文与衔接要求）。
- 浏览器五工具（`browser_open` 等）用独立 profile，不代表用户真实登录态；需要登录的站点需在工具配置的浏览器会话里自行登录。
- 图表预览是自绘 SVG 近似图，不是 PPTX 像素级还原；最终以生成的 pptx / pdf 文件为准。
- 应用重启后数据库新增表自动创建（`create_all` 只加表不改旧表），旧会话历史消息里的旧格式工具输出会退化为纯文本展示。

## 上下文、成本与执行节奏治理（v0.3）

设计原则：**所有估算都标注「估算」**（有模型返回的 `usage` 时以 usage 为准，否则按字符规则估算：CJK 约 0.7 token/字、其余约 4 字符/token）；默认保守（该问就问）；指标可关；显示位置固定、不打断阅读。

### 能力清单

- **上下文余量（P0）**：`GET /api/sessions/{id}/context?draft=` 返回快照（窗口、已用、各构成估算、百分比、来源 `usage|estimate`、是否偏低、各显示开关、预算、用量、压缩记录、已记住的批准、耗时校准系数）。「已用」定义为下一次请求的输入规模（系统提示 + 早期摘要 + 近期对话 + 当前输入）；最近一次模型调用返回了真实 usage 且之后没有发生压缩时，用「最后一次调用的输入 token + 当前草稿」校准（`last_prompt_tokens`），压缩后旧 usage 自动失效回退估算。进度条在输入框上方常驻但已降噪：常态为无边框透明细线，只显示「上下文 + 百分比」（完整数字与估算口径在悬停提示与明细里）；`>80%` 黄、`≥95%` 红时才显示「已用 / 窗口 · 百分比」；剩余 <10% 出现提示行。窗口上限按模型名自动匹配常见值，也可在设置页手填。
- **自动压缩（P0）**：`pending`（不在最近 `keep` 条内且未被摘要覆盖的旧消息）非空时，满足任一条件即自动压缩、不弹窗：① 估算占用达到 `auto_compact_pct`（默认 80%，可配 50–95；省 token 模式 ≤60%）；② **历史预算**：摘要 + 近期对话达到 12,000 token（省 token 模式 6,000）——窗口再大也保持历史精简；③ 条数兜底：可压缩旧消息 ≥16 条。策略：a) 早期对话 → 交给模型合并成**结构化阶段摘要**（固定五节：目标与约束 / 已完成与结论 / 文件与产物 / 未完成与下一步 / 工具调用要点；对话稿带工具调用名称、参数与结果摘要；保留路径/数字/命令；≤1200 字，硬上限 1600 字；超长按 14000 字分块最多 6 次合并；任一块失败不推进 `upto_id`）；b) 旧消息里的大段工具输出 → 原文存 `tool_archives`、meta 替换为摘要信封（只减小本地存储与界面卡片，不影响模型上下文，不计入节省 token）；c) 系统提示、最近 10 条（省 token 模式 6 条）、工作记忆永不压缩；d) `_build_history_lc` 正常不再截断，异常超限时附「较早的 N 条消息未发送」提示，不静默丢弃；e) **同轮裁剪**：一轮 ReAct 里工具结果总量超过 12,000 字符（省 token 模式 6,000）时，较旧的 ToolMessage 在发给模型时替换为 `{pruned:true}` 摘要信封，最新一条保留原文（不写回状态，界面/落库完整）。`compactions` 表记录每次压缩（kind / count / 前后 token / 摘要 / 原文存档列表）；`saved_tokens` 只统计摘要压缩。`POST /api/sessions/{id}/compress` 为手动「立即压缩」（保留最近 4 条）。
- **复杂度分析（P1）**：纯规则（不额外调模型、不加延迟），发送后立即以 `complexity` 事件返回：简单（直接答）/ 中等（1-3 步）/ 复杂（预计 N 步），依据包含是否需外部信息、是否多文件/多工具/批量、是否需生成产物、是否规划/拆解类长文本、是否开发实现类任务；复杂任务在提示词里要求先出计划并调用 `plan_task`，前端输入框下方显示结论与依据（`title` 可看规则）。
- **耗时估计与进度（P1）**：`plan_task` 按步骤内容规则估算每步区间（生成交付物 20-45s、分析计算 15-40s、搜索联网 12-35s、读取 5-15s、写入整理 10-25s）× 校准系数（最近 20 个计划样本实际/估算比值中位数，clamp 0.5–2.5），只输出区间（如「1-2 分钟」）并标注「估算」，绝不写精确秒数；计划审批卡、计划卡、输入框上方的实时进度条都会显示（已完成步数 / 当前步骤 / 已用时间 / 预计估算）；计划结束回填实际耗时写入 `gov.duration_samples` 用于校准后续估计。单步超时（默认 60s，可配 5–600s）发出 `step_slow` 事件，行内面板提供「继续等待 / 跳过 / 中止」（`POST /api/sessions/{id}/slow`），跳过返回 `code=step_skipped` 让 Agent 换方案，中止则停止任务。
- **执行前批准（P1，人在环）**：所有写文件（新建/追加低风险可记住；覆盖、删除、移动、>1MB 写入、命令执行、生成/覆盖交付物、访问新域名每次必问）、`shell_exec`、`plan_task` 计划确认、联网访问新域名都会先暂停。批准卡片固定四要素：**权限**（读/写/执行/联网/计划确认 + 低/高风险）、**工作方式**（工具 + 参数）、**下一步做什么**（一句话）、**怎么做**（路径 / 命令原文 / 步骤，可编辑后放行）。三个按钮：批准、批准并记住此类操作（仅低风险且带 `remember_key` 时出现，只在当前会话有效的 KV `gov.approvals.<sid>`，可在任务面板清除）、拒绝；高风险不出现「记住」。拒绝后工具返回 `approval_denied / plan_rejected`，提示词要求换方案或停下询问，不得绕过（如改用 python_exec 规避）。
- **token 节省与监控（P2）**：`usage` 事件与消息 meta 记录每次 `prompt/completion` 用量与 `cum_tokens`（模型未返回 usage 时按字符估算并标 `estimated`）；每条回复下方默认收起的「本次 / 累计」明细；`session_usage` 汇总会话累计、调用次数、最近 5 分钟速率与异常飙升检测（面板提示）；会话预算 `PUT /api/sessions/{id}/budget`（达到 80% 提醒、达到 100% 暂停并弹出询问：继续本次 / 提高预算 / 停止；暂停时不写入本轮消息、不调用模型，继续后带 `force_budget`）。tokens 节省自动生效：过长工具输出自动截断成摘要 + 原文存档（默认 12000 字符，省 token 模式 6000）、同一轮相同参数的重复工具调用直接省略（`data.dedup`）、`fs_read` 分段读取、系统提示精简；「省 token 模式」开关（设置页）更早压缩、保留更少消息、限制 `fs_read` 与工具返回长度。
- **新接口**：`GET/PUT /api/governance/config`、`GET/PUT /api/sessions/{id}/budget`、`GET /api/sessions/{id}/context`、`POST /api/sessions/{id}/compress`、`POST /api/sessions/{id}/slow`、`GET /api/archives/{id}`、`DELETE /api/sessions/{id}/approval-memory`。新表：`tool_archives`、`compactions`（启动自动建表，旧数据不动）。SSE 新事件：`complexity`、`usage`、`budget_paused`、`approval_remembered`、`step_slow`、`step_slow_resolved`；`POST /api/sessions/{id}/chat` 新增 `force_budget`；`POST /api/approvals/{id}` 的 `decision` 支持 `approve_remember`。

### 已知边界（v0.3）

- token 构成与耗时都是本地规则估算（按字符 / 步骤内容折算），不等于真实分词器与真实耗时；界面与接口统一标注「估算」，usage 可用时优先 usage校准。
- 自动压缩只处理「最近 N 条之外」的旧消息与工具归档；保留窗口内的消息不会被压掉（同一轮内的工具结果由 ReAct 循环的裁剪规则处理）。历史消息发给模型时本来就不含工具输出，所以工具归档不计入压缩节省。
- 「记住此类操作」只对带 `remember_key` 的低风险操作有效（工作区内新建/追加文件、生成新的交付物），且只在当前会话内生效；覆盖/删除/移动/命令/联网新域名永远每次询问。
- 复杂度是规则判断：可能对边界表达偏保守（例如把带「创建/报告/计划」的句子判成复杂）；Agent 仍可能在提示词要求下自行判断无须出计划直接执行，后端不强制。
- 阶段摘要需要额外模型调用（仅触发压缩的那一轮发生，超长会话最多 6 次合并），摘要失败时跳过本次对话压缩、不阻塞对话；摘要由模型生成，可能遗漏细节，关键路径与结论仍以原对话为准（原消息未删除，可在界面回看）。

## 上下文压缩与占用计量（v0.3.3）

> 完整设计与参数见 `docs/context-compression.md`。

- **为什么改**：旧版「已用」把一回合里多次模型调用的 `prompt+completion` 全部相加，且压缩后仍沿用压缩前的 usage，导致进度条不动（体感「压缩没用」）；自动压缩只看 80%×窗口（128k 下约 102k）与 16 条兜底，几乎不触发；摘要只有 500 字、不带工具调用，历史里工具输出本来也不进提示却被算进占用与节省；同一轮多次大工具输出没有总量上限。
- **占用计量**：`breakdown` 改为 `{system, summary, history, input}` 四段（= 下一次请求的输入）；`usage.last.last_prompt_tokens` 记录**最后一次**模型调用的输入规模，压缩后旧 usage 立即作废、回退估算，下一轮再校准；`during-turn` 的裁剪与 `past-turn` 摘要分开处理。
- **跨轮压缩**：三条触发（百分比 / 历史 12k token 预算 / 16 条兜底）；结构化五节摘要、带工具调用行、分块合并（≤6 次，仅推进已覆盖的 `upto_id`）、1600 字硬上限、失败不落库。
- **同轮裁剪**：`react.py::_prune_turn_messages` 按 12k 字符预算把较早 ToolMessage 换成 `{pruned:true}` 摘要，最新保留原文；不修改 state。
- **口径澄清**：`kind=tools` 的归档只影响本地存储与界面（「原文可回看」），`saved_tokens` 只统计 `kind=turns`。
- **验证**：新增 `compress_test.py` **35/35**、`ctx_ui_test.py` 更新为 **26/26**；回归 `gov_test.py` 56/56、`flow_test2.py` 56/56、`tools_test.py` 58/58、`ui_polish.py` 27/27、`ui_resize.py` 36/36、`ui_flow_test.py` 9/9、`ui_tools.py` 8/8；前端构建 `index-*.js/css` 已更新。

## 工具注册与暴露（v0.3.1）

补齐「后端能力已实现、但 Agent 清单里只有 4 个基础工具」的缺口，让 23 个工具真正能被模型看见、调得到、管得住。

### 注册与暴露

- **统一注册表**：23 个工具全部走 `app/tools/base.py` 的 `_REGISTRY`（`register / get_spec / all_specs`），每个 `ToolSpec(name, display_name, description, category, args_model, handler, default_enabled, danger, confirm, interactive)` 定义一次，`GET /api/tools`、LangChain 桥接、审批判定、审计筛选都从同一来源读取。
- **完整标准说明**：`full_description(spec)` = 工具说明 + `TOOL_LIMITS[name]`（限制条件、失败 `code` 列表）+ `RETURN_CONTRACT`（统一返回格式说明），通过 `StructuredTool.from_function(description=full_description(spec), args_schema=spec.args_model)` 交给模型；`spec_out` 里保留原文 `description` 给前端展示，并新增 `full_description / default_enabled / interactive`。
- **按会话动态加载**：`enabled_tool_names(db)` 从 KV `tool.enabled.<name>` 读开关，过滤被 `blocked_reason` 拦住的（`shell_exec` 还需「设置 → 命令执行」总开关），只把开启的工具 `bind_tools` 给模型；系统提示里的工具清单、`_TOOL_ROLES` 角色说明、`tools` 事件全部用同一份「当前可用工具」生成，未开启的工具不出现在提示里，模型不会尝试调用（即使强行调用也返回 `unknown_tool` 信封）。
- **默认策略**：只读类（`fs_read / fs_list / fs_search / kb_search`）默认开；写入类（`fs_write / fs_delete / fs_move / create_artifact`）默认开但每次走批准；`shell_exec` 与浏览器五工具默认关；开关持久化，重启保持。
- **浏览器拆分为独立工具**：原单一 `browser` 替换为 `browser_open / browser_click / browser_type / browser_screenshot / browser_extract` 五个工具（各有 args model 与 handler，委托 `browser_run(action=...)`），全部默认关、`danger=True`，系统提示与前端标签/图标/筛选同步更新。
- **计划步骤可指定工具**：`plan_task` 的 `steps` 与 `update_plan` 的 `revise` 支持 `{text, tool}`（也兼容纯字符串）；`tool` 必须当前可用，否则校验阶段直接 `invalid_tool` 且不弹审批；审批卡可编辑步骤文本与工具名；计划持久化与工作记忆里带「（步骤指定工具：xxx）」提示，执行到该步按指定工具调用。

### 批准衔接

- 有副作用的工具（写/删/移动文件、执行命令、生成交付物、访问新域名、浏览器截图）调用前必须走 `RunContext.ask(...)` 批准卡片，四要素固定：权限（`permission`）、工作方式（`method` = 工具 + 参数）、下一步（`next_step`）、怎么做（`how` = 可编辑命令 / 路径 / 步骤）。
- 低风险且带 `remember_key` 的（新建文件 `fs_write:create`、生成新交付物 `create_artifact:create`、新建截图 `browser_screenshot:create`）在卡片上出现「批准并记住此类操作」，只对当前会话同类生效；覆盖 / 删除 / 移动 / 命令 / 新域名高风险每次必问（不出现记住）。
- 拒绝后统一返回 `code=approval_denied / plan_rejected / danger_rejected / step_skipped`，提示词要求换方案或停下询问，不得换工具绕过（如用 `python_exec` 写文件、用 `http_request` 绕新域名批准）。
- 无 `RunContext` 的后台/`/api/tools/{name}/run` 路径不再跳过批准：写操作返回 `approval_denied` 或 `approval_required`，不落文件。

### 统一返回与分页

- 所有工具（含原有 `calculator / web_search / http_request / python_exec` 与浏览器`browser_extract`）返回统一信封 `{ok, summary, data, truncated, error, code}`；成功 `ok=true, error=""`，失败 `ok=false` 且 `error`、`code` 非空（如 `invalid_args / unknown_tool / approval_denied / timeout / not_found / divide_by_zero / invalid_expression / runtime_error / out_of_range`），不返回裸异常堆栈。
- 大结果截断并标 `truncated=true`，提供分页续读：`fs_read` 与 `browser_extract` 支持 `start_line / max_lines / max_chars`，返回 `data.next_start_line`（字符截断时该行重读），summary 附「下一页从 start_line=N 继续」；越界返回 `out_of_range`。
- 工具返回参与上下文压缩治理（大段输出归档到 `tool_archives`、原文可回看），工作记忆不参与压缩；每次调用计入 `usage` 并在回复下方显示本次 / 累计消耗；超过上限时 `react.py` 仍会截断 + 存档（默认 12000 字符、省 token 模式 6000）。

### 验证（v0.3.1，2026-12-31）

- 端到端工具验收 `tools_test.py` **58/58**：23 个工具注册与默认开关、请求 `tools` 与已开启一致、系统提示清单与 `tools` 一致且只含已开启、关闭 `calculator` 后请求/提示移除且幻觉调用返回 `unknown_tool`、开关重启持久化；`fs_read` 读工作区文件；`create_artifact` 弹审批 → 生成真实 xlsx → 拒绝不落文件；`fs_write / fs_delete` 必弹审批、拒绝不写；`shell_exec` 关闭返回 `disabled`、打开后审批四要素齐、批准执行、拒绝无输出；超长截断 + 分页续读（200 行 → 201 起读到 350）、`max_chars` 截断带下一行起点；`calculator` / `python_exec` 统一信封与失败 code；`python_exec` 写文件意图必须审批；计划 `{text, tool}` 审批 payload、计划持久化、revise 带 tool、未知工具 `invalid_tool`、用户编辑带 tool 生效；`browser_open` 单独开启后请求/提示一致、无 ctx 访问新域名 `approval_required`；全部审批卡四要素齐且 remember 仅在低风险。
- UI 验收 `ui_tools.py` **8/8**（Playwright + Edge）：工具页列出 23 个工具与全部必需工具名、默认开关状态（`fs_read` 开 / `shell_exec` 关 / `browser_open` 关）、点击开关并保持、计划审批卡片每步渲染工具输入框（预填 `fs_read` / `create_artifact`）、批准后流程跑完无报错、控制台 0 错误。
- 回归：`flow_test2.py` 56/56、`gov_test.py` 56/56、`ui_polish.py` 27/27、`ui_resize.py` 36/36、`ui_flow_test.py` 9/9。

### 已知边界（v0.3.1）

- 浏览器五工具中只有 `browser_open` 走了「新域名批准 + 请求/提示一致性」的完整验证；`browser_click / browser_type / browser_screenshot / browser_extract` 的注册、默认关闭、提示一致性、截图审批代码路径已覆盖，但未做真实站点的端到端联调（受网络与站点可达性影响）。
- 工作区新建文件 / 生成新交付物可在会话内记住，覆盖 / 删除 / 移动 / 命令 / 新域名仍每次必问，这是有意为之，不提供全局永久放行。
- `tool.enabled.<name>` 粒度到工具，不做到单个参数或目录的白名单；目录边界仍由工作区授权与路径校验负责。

## 已定的关键决策

- 产品名：**Agent 测试版**（内部标识 `agent-studio`）
- 登录：不做（字段 `owner_id` 预留）
- 联网搜索：默认 **cn.bing.com**（实测国内 0.22s、稳定、免 key），360 做降级，Tavily 有 key 可选
- 画布节点先做 6 种：start / llm / retrieval / tool / condition / output
- embedding：本地 fastembed（BGE 小模型，约 100MB，首次用时下载）
- 交付：仅 Windows，`setup.exe` 安装包，体积 300MB+ 可接受

## 许可证

[MIT](LICENSE) © 2026 xx-tt
