# 通用 Agent 平台 · 技术方案（v0.3）

> 状态：需求已确认，M0/M1 已实现
> 日期：2026-12-31
> 变更：v0.3 确认产品名「Agent 测试版」、搜索源选型（Bing CN 默认）、其余选项拍板

## 0. 一句话定位

一个**下载安装到本地就能用的桌面应用**：用户在窗口里**对话**、**上传知识库做 RAG**、用**画布搭工作流**、**注册自己的工具**，运行时基于 LangChain + LangGraph。

不绑死业务场景——能力是可组合的积木，后续加"技能/插件"不用改核心。

## 1. 需求确认摘要

| 维度 | 结论 | 实现口径 |
|---|---|---|
| 交付形态 | **本地桌面应用** | Electron 壳 + Vue 3 渲染层；FastAPI 后端作 sidecar 子进程，由主进程启动/回收 |
| 安装形态 | Windows 安装包 | `setup.exe`（electron-builder NSIS），带桌面/开始菜单快捷方式与卸载 |
| 账号体系 | 不需要 | 单机单用户；数据在 `%APPDATA%\agent-studio\` |
| 应用类型 | 通用 Agent 平台 | 对话/知识库/工作流/工具四大能力 |
| Agent 能力 | RAG + 工具 + 编排 + 记忆 | 四块都做，分阶段落地 |
| 技术栈 | FastAPI + Vue 3 | 前端 Vite 构建后随应用分发 |
| 编排形态 | 模板 + 画布 | 模板与画布编辑同一份 DSL |
| 模型 | API Key 已有，可配置多家 | OpenAI 兼容统一网关，可切换 |
| 工具 | 搜索/计算/代码/HTTP + 自定义 | 可插拔工具注册表 |
| 知识库 | 应用内自建上传 | 解析 → 切分 → 向量化 → 检索；默认本地 embedding（不花 API 钱） |

## 2. 总体架构

```
┌─ Electron 桌面壳 ──────────────────────────────────────────────────┐
│ 主进程 main：单实例锁 · 选端口 · spawn sidecar · 健康检查 · 退出清理   │
│ 渲染进程 renderer：Vue 3 页面（对话 / 知识库 / 画布 / 工具 / 设置）    │
└──────────────┬────────────────────────────────────────────────────┘
               │ REST + SSE → http://127.0.0.1:{port}/api（带 X-Local-Token）
               ▼
┌─ Python sidecar（server.exe）──────────────────────────────────────┐
│ FastAPI 接口层 → LangGraph 编排层 → 能力层（RAG / 工具 / 记忆 / 网关） │
└──────────────┬────────────────────────────────────────────────────┘
               ▼
本地数据目录  %APPDATA%\agent-studio\ ：app.db · chroma\ · uploads\ · models\ · logs\
```

### 2.1 进程模型（启动顺序）

1. 主进程拿单实例锁，取一个**空闲端口**（由系统分配，避免冲突），生成一次性 `LAUNCH_TOKEN`。
2. spawn `server.exe --port {port}`，token 通过环境变量传入。
3. 轮询 `/health`（最多约 15s）；窗口先显示启动页（骨架/loading），**不白屏**。
4. 就绪后窗口加载 `http://127.0.0.1:{port}` —— **FastAPI 直接托管 Vue 构建产物**（同源，没有 CORS/CSP 麻烦）。
5. 退出：主进程 `before-quit` kill sidecar；sidecar 端也监听父进程退出，双保险。
6. 开发模式：`vite dev`(5173) + `uvicorn --reload`(8000) + Electron 加载 5173；生产模式走第 4 步。

## 3. 技术选型

### 3.1 后端

| 部件 | 选型 | 理由 / 取舍 |
|---|---|---|
| 框架 | FastAPI + Pydantic v2 | 异步、自动文档、依赖注入适合做令牌校验 |
| 运行时 | Python 3.11+（本机 3.13） | LangChain 生态原生 |
| LLM 框架 | `langchain-core` + `langchain-openai` | 只用积木（messages、tools、retriever、splitter），**不用已过时的高层 AgentExecutor** |
| 编排引擎 | `langgraph` + `langgraph-checkpoint-sqlite` | 状态机显式可控，支持中断/恢复/人工确认 |
| ORM | SQLAlchemy 2.0 async + aiosqlite | 开发/桌面端都是 SQLite，零部署；换 PG 只改连接串 |
| 向量库 | Chroma（嵌入式 PersistentClient） | 零部署、带过滤；用 `VectorStore` 接口包一层，日后可换 |
| Embedding | `fastembed` 跑 `BAAI/bge-small-zh-v1.5`（ONNX） | **不装 torch**、约 100MB、CPU 可跑、中文好；可切云端 API |
| Rerank | 先不做（第二阶段 bge-reranker） | 先保证链路通 |
| 文档解析 | pypdf / python-docx / markdown / plain | 先支持 PDF/Word/TXT/MD；扫描件 OCR 不做 |
| 切分 | RecursiveCharacterTextSplitter | chunk ≈ 600 token，overlap ≈ 80 |
| 流式 | SSE（`StreamingResponse`） | 简单够用；事件协议见 §6 |

### 3.2 前端

| 部件 | 选型 | 理由 |
|---|---|---|
| 框架 | Vue 3 + Vite + TypeScript | 你指定 |
| 状态 | Pinia | 会话、流式消息、工作流草稿 |
| UI | Element Plus 或 Naive UI | 表格/表单/抽屉开箱即用 |
| 画布 | **Vue Flow**（`@vue-flow/core`） | Vue 生态最成熟的节点流程图库 |
| Markdown | markdown-it + highlight.js + KaTeX | 代码块、表格、公式 |
| 请求 | axios + fetch stream | 普通接口 axios，SSE 用 fetch |

### 3.3 桌面端与打包

| 部件 | 选型 | 理由 / 取舍 |
|---|---|---|
| 桌面壳 | **Electron** + `electron-builder`（NSIS） | Node 22 已装；出 setup.exe 最省事，Vue 页面不改 |
| 后端打包 | PyInstaller `--onedir`（**不选 onefile**） | onefile 每次启动解压到 temp 太慢；onedir 启动快、好排查 |
| 进程通信 | 本地 HTTP + SSE | 与开发模式一致，不写 IPC 桥 |
| 本地鉴权 | `LAUNCH_TOKEN` 环境变量 + `X-Local-Token` 头 | 防止本机其它程序随便调本地 API |
| 体积预估 | 安装包约 300–450MB | Electron ~150MB + Python 运行时 + 依赖；embedding 模型首次用 RAG 时再下载（带进度） |

### 3.4 关于 embedding 的澄清

- 知识库在**应用内自建上传**（新建知识库 → 上传/粘贴 → 自动解析切分入向量库），你不需要手写 API。
- 向量化和检索**可以完全本地做**（fastembed + Chroma），不花 API 钱；另一条路是云端 embedding 接口（省 CPU、免下载模型）。两条都做成配置项，**默认本地**。
- 真正必须用 API Key 的只有大模型生成这一步。

## 4. 模块设计

### 4.1 模型网关（`app/llm/`）

- 统一成 OpenAI 兼容的 `ChatOpenAI(base_url, api_key, model)`，供应商只是配置项：DeepSeek / OpenAI / 通义 / 智谱。
- `model_configs` 表存供应商配置，`api_key` 用 Fernet 加密存库（主密钥放 `.env`），前端只返回掩码。
- `chat`、`embedding` 可分别指定默认模型；调用失败可按 fallback 链降级。
- 流式输出统一产出内部事件：`token` / `tool_call` / `tool_result` / `citation` / `done` / `error`。

### 4.2 RAG 知识库（`app/rag/`）

入库：上传 → 解析 → 切分（带 heading 元数据）→ embedding → Chroma（collection = kb_id）→ 元数据落 SQL。
查询：问题向量化 → top-k 检索（默认 5，分数阈值过滤）→ 拼上下文（编号 chunk）→ 生成 → 引用 `[1][2]` → 前端可点开看原文。

- 文档状态机：`pending → parsing → indexing → ready / failed`（后台任务，不阻塞上传响应）。
- 检索测试接口：不经过 LLM，直接看召回片段和分数。
- 删除：删文档同时删 chunk 元数据和向量（按 doc_id 过滤）。

### 4.3 工具系统（`app/tools/`）

注册表 `ToolSpec`：`name`、`description`、`input_schema`（Pydantic 生成）、`handler`、`needs_approval`、`timeout`、`enabled`。

内置工具：
- `web_search`：默认 **cn.bing.com**（实测国内 0.22s 稳定、免 key、返回 10 条可解析结果）；360（so.com）作故障降级；Tavily 需 key、可达但 2.3s，留作可选配置。实测：百度 / DuckDuckGo / Brave / Google 全部超时，searx.be TLS 失败，Sogou 302 反爬
- `calculator`：安全表达式求值（ast 白名单，不用 eval）
- `python_exec`：受限子进程（超时、内存上限、禁网）；**默认关闭，打开需人工确认**
- `http_request`：GET/POST，域名白名单 + 超时 + 响应截断

用户自定义工具（两种形态，逐步支持）：
1. **声明式 HTTP 工具**：表单填 名称/描述/方法/URL 模板/参数 JSON Schema/headers，存库即生效。
2. **代码插件**：`plugins/` 目录下的 Python 文件注册函数，启动扫描加载。

执行器：参数校验 → 超时控制 → 异常转成模型可读错误 → 审计写 `run_events` → 可配置审批中断。

### 4.4 工作流编排（`app/orchestration/`）

**DSL（唯一事实来源）**：

```json
{
  "nodes": [
    {"id": "start", "type": "start"},
    {"id": "n1", "type": "llm", "data": {"model": "default", "prompt": "...", "system": "..."}},
    {"id": "n2", "type": "retrieval", "data": {"kb_id": "...", "top_k": 5}},
    {"id": "n3", "type": "tool", "data": {"tool": "web_search"}},
    {"id": "n4", "type": "condition", "data": {"expr": "state.score > 0.5"}},
    {"id": "n5", "type": "human_approval", "data": {"message": "确认后继续"}},
    {"id": "end", "type": "output", "data": {"template": "..."}}
  ],
  "edges": [{"source": "start", "target": "n1"}]
}
```

- 节点类型（先 6 种）：`start` / `llm` / `retrieval` / `tool` / `condition` / `output`；第二阶段加 `human_approval`、`loop`。
- 编译：DSL → 校验（DAG、引用完整性、必填参数）→ 生成 LangGraph `StateGraph`（state：`messages`、`last`、`vars`、`citations`）。
- 检查点：`SqliteSaver` 落盘，支持中断恢复、人工确认后继续。
- 模板库：预置 4 个——知识库问答、联网搜索助手、写作助手、数据分析（调计算器/代码）。
- 同一份 DSL 两种用法：画布保存 → 存库；模板 → 直接可运行；对话"智能模式"= 内置通用 ReAct Agent。

### 4.5 记忆（`app/memory/`）

- 短期：最近 N 轮（按 token 预算截断）+ 更早的滚动摘要。
- 长期：后台从对话抽取事实条目存 `memories`，检索时按相关性/新近度注入；可查看、可删、可关闭。

### 4.6 本地单用户与安全边界

- 单机单用户，安装即用，无账号；数据落 `%APPDATA%\agent-studio\`（app.db、chroma、uploads、models、logs）。
- 本地 API 只绑 `127.0.0.1` 随机端口，Electron 启动时生成一次性 `LAUNCH_TOKEN` 通过环境变量传给 sidecar；每个请求带 `X-Local-Token`。
- 需要多用户共享部署时：所有表保留 `owner_id` 字段 + `get_owner()` 依赖，届时接入账号系统即可。

### 4.7 可观测（执行轨迹）

- `runs`（一次执行）+ `run_events`（每步：LLM 请求、工具调用、检索结果、耗时、token）。
- 前端在消息下可展开"执行过程"；日志同时落 `logs\app.log`，方便用户发给你排查。

## 5. 数据模型（核心表）

| 表 | 关键字段 |
|---|---|
| `sessions` | id, owner_id, title, agent_type, created_at |
| `messages` | id, session_id, role, content, tool_calls json, usage json, created_at |
| `knowledge_bases` | id, owner_id, name, embed_model, created_at |
| `documents` | id, kb_id, filename, status, size, error, created_at |
| `chunks` | id, doc_id, kb_id, ordinal, content, heading, char_count |
| `workflows` | id, owner_id, name, description, dsl json, version, created_at |
| `tools` | id, owner_id, name, type(http/code), description, input_schema json, config json, enabled |
| `memories` | id, owner_id, content, source, created_at |
| `runs` | id, owner_id, session_id, workflow_id, kind, status, input, output, error, latency_ms |
| `run_events` | id, run_id, seq, type, payload json, latency_ms, tokens |
| `model_configs` | id, provider, base_url, api_key_enc, model, kind, is_default |

## 6. 接口概览

基址 `http://127.0.0.1:{port}/api`，请求头 `X-Local-Token`。

```
会话/对话
  GET    /api/sessions
  POST   /api/sessions
  GET    /api/sessions/{id}/messages
  POST   /api/sessions/{id}/chat        → SSE 事件流
  POST   /api/runs/{run_id}/resume      → 中断后恢复（审批/继续）
知识库
  /api/kbs  CRUD
  POST   /api/kbs/{id}/documents        → multipart 上传
  GET    /api/kbs/{id}/search?q=&k=     → 检索测试
工作流
  /api/workflows  CRUD
  POST   /api/workflows/validate        → DSL 校验
  POST   /api/workflows/{id}/run        → SSE 事件流
工具
  /api/tools  CRUD
  POST   /api/tools/{id}/test           → 试调
设置/轨迹
  /api/model-configs  CRUD（key 掩码）
  GET    /api/runs/{id}/events
```

SSE 事件格式：`event: token | tool_call | tool_result | citation | node_start | node_end | done | error`，`data: {json}`。

## 7. 前端页面

| 页面 | 内容 |
|---|---|
| 对话 `/chat` | 会话列表（左）+ 消息流（中，Markdown/代码/引用/工具卡片）+ 输入框（选知识库、选模式） |
| 知识库 `/knowledge` | 库列表 → 文档列表（状态/大小）→ 上传（拖拽）→ 检索测试；chunk 预览 |
| 工作流 `/workflows` | 模板列表 + 我的工作流；新建/复制/删除；试运行面板 |
| 画布 `/workflows/{id}/edit` | Vue Flow：左节点面板、中画布、右属性面板；连线、删除、校验、保存、运行高亮 |
| 工具 `/tools` | 内置工具开关 + 自定义工具表单 + 试调 |
| 设置 `/settings` | 模型供应商配置（base_url/key/model/默认模型） |

## 8. 里程碑（按顺序推进，每个里程碑可独立验收）

| 阶段 | 内容 | 验收标准 |
|---|---|---|
| **M0 骨架** | 仓库结构、配置、依赖、SQLite 建表、`/health`、Electron 壳能 spawn 通 sidecar、前端脚手架 | `npm run dev` 能起窗口显示页面；主进程能起停 sidecar；健康检查通过 |
| **M1 对话主链路** | 会话/消息、SSE 流式、模型网关、多轮上下文 | 窗口里连续聊，流式打字；能切换模型供应商 |
| **M2 工具调用** | 工具注册表、4 个内置工具、ReAct 循环、执行轨迹 | 问"算一下 23*17"能调工具并展示过程 |
| **M3 RAG** | 知识库/文档/切分/embedding/Chroma/检索/引用、本地↔API 切换 | 上传 PDF 后提问能引用原文，回答带 [1] 可点开 |
| **M4 工作流引擎 + 模板** | DSL、校验、编译 LangGraph、4 个模板、运行 SSE | 任意模板能跑；非法 DSL 有明确报错 |
| **M5 画布** | Vue Flow 编辑 DSL、节点面板、属性面板、画布运行高亮 | 画"检索→LLM→输出"并跑通 |
| **M6 打包** | 记忆、自定义工具、日志、PyInstaller onedir、electron-builder NSIS、首启引导、卸载清理 | `setup.exe` 装到干净目录 → 启动 → 对话可用 → 卸载干净 |

## 9. 关键取舍与风险

| 取舍 | 说明 | 缓解 |
|---|---|---|
| PyInstaller 打包 chromadb/fastembed | hidden imports / native 依赖（onnxruntime 等）容易漏 | spec 用 `collect_all`；每个里程碑做一次打包冒烟；兜底走 embedding API |
| 启动耗时 / 首屏 | sidecar 起来要 1–3s，窗口白屏难看 | Electron 先开窗口显示启动页；就绪再切真实 UI |
| 子进程泄漏 | 强杀 Electron 时 sidecar 残留 | 父进程退出监听 + `before-quit` kill；启动时清残留 |
| 未签名 exe | 首次运行 SmartScreen 提示 | 文档说明；后续可自签 |
| 体积 300MB+ | Electron 体积大 | 模型不打包、首次用时下载；说明写清楚 |
| Chroma 嵌入式 | 写并发一般，单用户够用 | 抽象接口，日后可换 |
| 本地 embedding | 首次下载模型、CPU 慢 | 懒加载 + 可切 API；下载显示进度 |
| 代码执行工具 | 本地子进程沙箱不够安全 | 默认关闭/需审批；上公网前改 Docker 沙箱 |
| 画布自由度 | 只支持固定节点集 | 节点集列清楚；循环放第二阶段 |

## 10. 已确认的决定（2026-12-31）

| 项 | 决定 |
|---|---|
| 产品名 | **Agent 测试版**（安装包显示名 / 窗口标题）；仓库与包标识用 `agent-studio` |
| 登录 | 不做，先空着；保留 `owner_id` 字段 |
| 联网搜索 | 默认 **Bing 中国**（实测 0.22s、5/5 稳定、免 key）；360 降级；Tavily 可选（需 key） |
| 本地 embedding | 接受，首次下载约 100MB（fastembed / BGE 小模型） |
| 画布节点 | 简单为主，先 6 种：start / llm / retrieval / tool / condition / output |
| 平台 | 只做 Windows 安装包 |
| 体积 | 300MB+ 可接受 |

## 11. 目录结构建议

```
agent-studio/
  desktop/                 # Electron 壳
    main.js                # 单实例、选端口、spawn/回收、健康检查、启动页
    preload.js             # 暴露 window.agentRuntime（端口、token、版本）
    package.json           # electron-builder 配置（nsis）
    build/icon.ico
  backend/
    server.py              # sidecar 入口：读 --port/LAUNCH_TOKEN，起 uvicorn
    app/
      main.py
      core/                config.py  deps.py  security.py  errors.py
      db/                  base.py  models.py  session.py
      api/                 sessions.py  chat.py  kbs.py  workflows.py  tools.py  settings.py  runs.py
      llm/                 gateway.py  providers.py
      rag/                 loader.py  splitter.py  embedder.py  store.py  retriever.py
      tools/               registry.py  executor.py  builtin/  custom.py
      orchestration/       dsl.py  compiler.py  nodes.py  runtime.py  templates.py  state.py
      memory/              short_term.py  long_term.py
      services/            document_service.py  workflow_service.py
    requirements.txt
  frontend/
    src/
      views/               Chat  Knowledge  Workflows  Canvas  Tools  Settings
      components/          flow/  chat/  common/
      api/  stores/  router/
  packaging/
    pyinstaller.spec
    build.ps1              # 前端构建 → 后端 PyInstaller → electron-builder
  .env.example
```

---

## 12. v0.2 实现对照（2026-12-31）

前面 0-11 节是最初的设计方案，实际落地时做了如下取舍与扩展（以代码为准）：

### 12.1 模块落点

| 设计里的目录 | 实际实现 |
|---|---|
| `tools/registry.py + executor.py` | `app/tools/base.py`（`ToolSpec` + 注册表 + `spec_out`）、`app/tools/result.py`（统一返回信封 `ok/fail/parse_result`） |
| `tools/builtin/` | `fs_tools.py` `shell_tool.py` `browser_tool.py` `artifact_tool.py` `memory_tools.py` `plan_tools.py` `kb_tool.py` + 原有 `web_search` `calculator` `http_request` `python_exec` |
| `rag/` | `app/core/kb.py`（切块 + BM25 关键词检索，中文按双字切分）+ `app/core/extract.py`（xlsx/docx/pptx/pdf/html/文本文本抽取）；**没有** embedding / Chroma |
| `orchestration/` | `app/api/workflows.py`（步骤式工作流 + `{参数}` 渲染，线性执行，不编译 LangGraph 图）；`Workflow.graph` 存画布节点与连线 |
| `memory/` | `app/core/session_state.py`（`SessionMem` 工作记忆、`Memory` 长期记忆、`TaskPlan` 计划）+ `ChatSummary` 上下文压缩（旧消息累计 ≥6000 字或 ≥16 条触发一次摘要） |
| 未列的模块 | `app/core/workspace.py`（目录白名单、审计、备份与回滚、shell 配置）、`app/core/context.py`（`RunContext` / 审批 `Approval` + `resolve_approval`）、`app/core/artifacts.py`（pptx/docx/xlsx/pdf/图片生成与自绘 HTML 预览）、`app/api/workspace.py`（工作区/审计/记忆/审批/产物/预览/回滚接口） |

### 12.2 执行上下文与审批

- `ContextVar` 里的 `RunContext` 携带 `session_id`、`cancel`、`emit`、`ask`；LangGraph 图在独立 `pump()` task 中推进，事件经队列汇到 SSE。
- `ask(kind, title, summary, payload, timeout)` 创建 `Approval(id, Future)` 放入全局表，前端 `POST /api/approvals/{id}` 返回 `{decision, edited}`；`/stop` 会把所有待审批置为拒绝。
- 工具内对 `edited` 重新校验（shell 的命令/工作目录重新过白名单与危险规则；plan 的步骤替换后落库）。

### 12.3 安全边界

- 所有路径经 `resolve_in_roots` 解析并 `is_within`（normcase 前缀）校验，越界直接失败并记审计（实测 `../app.db`、`C:/Windows/temp_x.txt` 均被拒绝）。
- 备份在 `data/backups/`（文件 `*.bak`、目录 `*.zip`），`file_changes` 记 `existed / backup_path / rolled_back`，`rollback_change` 单条逆序恢复，`rollback_session` 逆序遍历未撤销改动。
- `shell_exec` 三重限制：设置页总开关 + 工具开关 + 命令名白名单；`META_CHARS` 拒绝管道/重定向/串联/命令替换；`DANGER_PATTERNS` 命中直接 `danger_rejected`，不进入审批。
- 浏览器用 `launch_persistent_context(user_data_dir=settings.browser_profile_dir)`，与用户真实 profile 隔离。

### 12.4 数据库新增表

`audit_logs` `file_changes` `memories` `session_memories` `task_plans` `artifacts` `chat_summaries` `workflows` `workflow_runs` `kb_documents` `kb_chunks`；`create_all` 只增表，不改旧表；SQLite 开 WAL + `busy_timeout` + `connect_args.timeout=15` 以支撑并发写（SSE 会话与工具调用同时写库）。

### 12.5 验收与测试

- 脚本化 mock（OpenAI 兼容流式）跑端到端 54 项断言全通过：验收任务「读 `sales.xlsx` → 按区域汇总 → 生成带原生图表的 `reports/区域销售汇总.pptx` → 预览」、覆盖确认 + 回滚、拒绝后文件不变、计划编辑、失败换方案、命令编辑执行、危险命令拒绝、记忆注入/删除、知识库引用、长对话压缩、工作流参数渲染、路径穿越拒绝。
- Playwright + 系统 Edge 无头截图检查 8 个页面与交互（审批 diff、计划编辑、产物预览抽屉、任务抽屉、画布连线、审计表格），控制台无错误。

---

## 13. v0.3 上下文、成本与执行节奏治理（2026-12-31）

### 13.1 设计原则

- 所有估算必须标注「估算」：有模型返回的 `usage` 时以 usage 为参考并标注来源；拿不到时按字符规则估算（CJK 约 0.7 token/字、其余约 4 字符/token），**不为显示指标增加任何额外模型调用**（唯一例外是触发压缩时的阶段摘要，属于压缩策略本身）。
- 默认保守：写文件、命令执行、联网新域名、计划确认都先暂停问人；估算耗时只给区间（「1-2 分钟」），不写精确秒数。
- 指标可关：设置页可关闭上下文进度条 / 消耗统计 / 复杂度提示；「省 token 模式」为可选开关。

### 13.2 后端落点

| 模块 | 内容 |
|---|---|
| `app/core/governance.py`（新） | `estimate_tokens` / `fmt_tokens` / `fmt_seconds_range`；KV `gov.*` 配置（`context_window` / `auto_compact_pct` / `step_timeout` / `saver_mode` / `show_*`）；`auto_window` / `resolve_window`；`analyze_complexity`（纯规则：`_SIMPLE_RE`、`_ARTIFACT_WORDS`、`_PRODUCE_WORDS`、`_ANALYZE_WORDS`、`_READ_WORDS`、`_NET_WORDS`、`_WRITE_WORDS`、`_MULTI_RE`、`_BATCH_WORDS`、`_BUILD_WORDS`、`_PLAN_WORDS`）；`estimate_step_seconds` + `refresh_factor`（最近 20 个计划样本实际/估算比值中位数，clamp 0.5–2.5）+ `record_plan_sample`；会话预算 `get_budget/set_budget`；`session_usage`（累计、调用次数、最近 5 分钟速率、异常飙升）；`Compaction` 记录与 `ToolArchive` 原文存档；`remembered_approvals / remember_approval / clear_remembered`（`gov.approvals.<sid>`）；`host_approved / approve_host`（`gov.net_hosts.<sid>`） |
| `app/core/context.py` | `RunContext` 增加 `tool_cache`（同轮去重）与 `slow_waiters`；`ask()` 增加 `permission / method / next_step / how / risk / remember_key` 并写入 payload（仅 `risk=low` 且有 `remember_key` 才给「记住」）；`resolve_approval` 支持 `approve_remember`；`create_slow_waiter / resolve_slow`；`stop()` 同时让慢步骤等待返回 `abort` |
| `app/agent/react.py` | 自研 `call_tools` 节点：同轮同参去重（`data.dedup`）、`_cap_output` 过长截断 + 原文存档（12000 / 省 token 模式 6000 字符）、`_wait_with_slow_prompt` 单步超时发 `step_slow` 并等 `continue / skip / abort`（skip → `code=step_skipped`、abort → `code=aborted` 并停止）、未知工具返回 `unknown_tool` |
| `app/api/chat.py` | `ChatIn.force_budget`、`SlowIn`；`complexity` / `usage` / `budget_paused` 事件；预算用尽检查提前到写入用户消息之前（暂停不落库）；`_compact`（工具大输出归档 + 早期对话阶段摘要，写入 `compactions`）；`_prepare_history`（按窗口占比 / 兜底条数触发自动压缩；省 token 模式更早、保留更少）；`context_snapshot`；`_estimate_usage_fallback`；新路由 `GET /sessions/{id}/context`、`POST /sessions/{id}/compress`、`POST /sessions/{id}/slow` |
| `app/core/session_state.py` | `plan_out` 为每步给出 `est_lo / est_hi`，计划级 `estimate{lo,hi,text,estimated,factor,base_lo,base_hi}` 与 `elapsed_seconds`；`update_plan` 记录 `t0 / t1` 并在计划结束时 `record_plan_sample` 回填实际耗时 |
| 工具审批四要素 | `fs_tools._confirm` 统一带四要素；`fs_write` 新建 / 追加低风险可记住（`fs_write:create / fs_write:append`），覆盖、>1MB 写入高风险每次必问；`create_artifact` 新建可记住（`create_artifact:create`）、覆盖必问；`plan_task` 带 `est_total` 且 `permission=计划确认`；`shell_exec` / `fs_delete` / `fs_move` 高风险；`browser_open` / `http_request` 访问未批准域名时 `kind=network`、`permission=联网`，同一会话同一域名只问一次；`browser_screenshot` 新建可记住（`browser_screenshot:create`）、覆盖必问；`python_exec` 检测写意图时 `kind=code_exec` 高风险必问 |
| 新表 | `tool_archives`（原文存档：会话、消息、工具、label、内容、字符数）、`compactions`（kind / count / 前后 token / 摘要 / archives JSON） |
| `prompts.py` | 计划段补充复杂度规则与「先 `plan_task`、耗时只报区间」；新增【执行前批准与人在环】段：四要素、拒绝后的错误码含义、拒绝后不得绕道（尤其不得改用 `python_exec` 规避）、会话级「记住」仅低风险、超时暂停的三种选择 |

### 13.3 前端落点

- `ChatView.vue`：用户消息模板改为极简行内式、整体靠右（`.user-body` > `.user-text`，正文右侧保留 `.user-mark`「你」小标签；按实际渲染行数 `measureUsers()` 判断是否超过 2 行，折叠显示「已折叠 · 共 N 字 / 展开」，展开用 `-webkit-line-clamp` 显隐），行尾操作条为 `复制 / 引用`（`copyUser()` / `quoteUser()`，纯文本引用不走 markdown）；AI 消息操作条同样常驻（`.msg-actions` 不再默认透明），新增 `insertQuote()` 复用引用前缀逻辑；上下文进度条与明细、计划实时进度、复杂度 / 消耗小字、每条回复的 token 明细、单步超时面板、批准四要素卡与三个按钮、预算暂停弹窗、压缩记录弹窗、原文存档弹窗、任务抽屉的消耗预算 / 压缩记录 / 已记住的批准；`sendPrompt(text, {forceBudget})` 处理新增 SSE 事件；`refreshContext()` 在加载会话、流结束、保存预算、答完审批后刷新。
- `ToolResult.vue`：计划卡每步「约 X-Y 秒」区间与计划级「预计 N 分钟（估算）」、非进行中时显示实际耗时；`compacted` 归档卡与「展开原文」。
- `styles.css`：移除旧蓝底用户气泡（`.msg.user .bubble` / `.avatar.user`），新增用户弱化样式与全部治理 UI 样式；AI 输出（`.msg.assistant .bubble`）样式保持不变。
- `SettingsView.vue`：新增「上下文与成本治理」卡（窗口、自动压缩阈值、单步超时、耗时校准系数只读、省 token 模式、三个显示开关）。

### 13.4 验证

- 脚本化 mock 端到端：v0.2 回归 56 项（新增 create_artifact 新建审批四要素与 complexity 首事件断言）+ v0.3 治理 56 项，共 112 项全部通过（复杂度三档、上下文快照/草稿/明细、usage 事件与 meta、预算暂停不落库 + `force_budget` 继续、新建文件 `approve_remember` 后同会话不再问且跨会话仍问、覆盖高风险无「记住」、联网新域名批准与拒绝、同轮去重、计划耗时估算/实际回填/样本校准、单步超时跳过、自动压缩（工具输出归档 + 阶段摘要 + 原文回看）、手动压缩、省 token 模式截断、显示开关关闭、窗口与阈值配置生效）。
- Playwright + 系统 Edge 无头截图：浅色 / 深色用户消息对比（改前 `before/` 蓝气泡 vs 改后 `after/` 灰色行内标记、深色 `#2A2A2A`）、长输入折叠与展开、上下文进度条正常 / 黄 / 红三态与明细、计划耗时与结果卡、批准四要素卡（含「批准并记住此类操作」）、预算暂停弹窗、压缩记录弹窗、原文存档弹窗、任务抽屉消耗预算与压缩记录、设置页治理卡、单步超时面板；控制台 0 错误。

## 14. 便携化：独立目录 D:/AgentTest（2026-12-31 晚）

目标：Agent 产生的一切（代码、数据、下载、发布包）收进独立文件夹，不写 IDE 工作区、不写 `%APPDATA%`；提供一键安装与快捷方式。

- **新位置**：`D:/AgentTest/`（项目从原开发工作区整体迁来，原 `%APPDATA%\agent-studio\data` 迁到 `D:/AgentTest/data` 后删除旧目录）。目录：`backend/ frontend/ desktop/ docs/ scripts/ tests/ data/ downloads/ releases/` + `一键安装.bat / 启动Agent.bat / 打包发布.bat / README.md`。
- **后端默认数据目录**：`app/core/config.py::_default_data_dir()` 改为便携解析——源码布局下取 `backend/app/core/config.py` 的 `parents[3]`（项目根）`/data`；冻结 exe 取 exe 同级 `data`；都不成立才退回 `%APPDATA%\agent-studio`。`AGENT_DATA_DIR` 仍可覆盖。
- **桌面壳**：`desktop/main.js` 新增 `resolveRootDir()`（打包版 = exe 目录，开发/便携版 = `desktop/..`），`dataDir = <root>/data`、`downloadDir = <root>/downloads`；`session.defaultSession.setDownloadPath(downloadDir)` 把应用内「下载」固定到 `downloads\`；两者启动时自动创建。
- **临时文件**：`tools/python_exec.py` 的临时脚本从系统 `%TEMP%` 改为 `data/tmp/agent_py_*`，执行完/超时/取消后清理。
- **一键安装**：`一键安装.bat`（UTF-8 + CRLF，`chcp 65001`）——不在 `D:/AgentTest` 时先 robocopy 整包到 `D:/AgentTest`（排除 `node_modules/.venv/data/downloads/releases`）；检查/创建 `backend\.venv` 并验证 `fastapi/uvicorn/sqlalchemy/pydantic_settings`（缺则 `pip install -r requirements.txt`）；缺 Electron 时 `npm install`、缺 `frontend\dist\index.html` 时 `npm install && npm run build`；若新 data 无 `app.db` 且旧 `%APPDATA%\agent-studio\data\app.db` 存在则迁移；调用 `scripts\make-shortcuts.ps1` 建快捷方式；默认启动应用，`--no-start` 只安装。
- **快捷方式**：`桌面\Agent 测试版.lnk`、`开始菜单\Agent 测试版.lnk`、`D:/AgentTest/启动 Agent 测试版.lnk`；目标 `desktop\node_modules\electron\dist\electron.exe`，参数 `"D:/AgentTest/desktop"`，工作目录 `desktop`，图标 `desktop\assets\icon.ico`。`启动Agent.bat` 同样直达（清空 `ELECTRON_RUN_AS_NODE`）。
- **打包发布**：`打包发布.bat` → `scripts\package.ps1`（版本号读自 `config.py`）→ `releases\AgentTest-v0.3.0.zip`（约 0.71 MB：源码 + `frontend/dist` + 脚本 + `使用说明.txt`，排除 `.venv/node_modules/data/downloads/releases/__pycache__`）；zip 条目名带 UTF-8 标志（Python zipfile 校验为 0x800）。
- **验证**：新位置 `backend\.venv\Scripts\python.exe` 导入正常；不设 `AGENT_DATA_DIR` 时 `settings.data_dir == D:/AgentTest/data`；`一键安装.bat --no-start` 实跑成功（3 个快捷方式生成）；从解压后的发布包临时目录再跑一次安装脚本成功（复制→依赖→快捷方式）；从 `D:/AgentTest/desktop` 启动 Electron，后端 `127.0.0.1:56051` 健康 0.3.0，`app.db-wal` 写入时间落在 `D:/AgentTest/data`，旧 `%APPDATA%\agent-studio` 不再被写并已删除，工作区无多余文件。
- **已知限制**：未做 PyInstaller `server.exe` + electron-builder `setup.exe`（仍属 M6）；发布包不含依赖，目标机首次安装需要 Python/Node 与网络，或直接整目录拷贝 `D:/AgentTest`。

### 14.1 补遗：Electron 自身 userData 也收进包内（2026-12-31 18:09）

- 现象：便携化后检查发现 Electron 仍会在 `%APPDATA%\agent-studio-desktop\` 重建 Chromium 缓存 / Local Storage / 偏好（`desktop/main.js` 未重定向 `userData`）。
- 修复：`desktop/main.js` 顶部（require 之后、`app.whenReady()` 之前）新增 `portableUserDataDir()` 与 `app.setPath('userData', …)` / `app.setPath('sessionData', …)`，统一指向 `<root>\electron-data`（开发/便携版 = `desktop\..`，打包版 = exe 所在目录）；失败仅记日志不阻塞启动。原目录内容已复制进 `D:/AgentTest/electron-data`，随后删除 `%APPDATA%\agent-studio-desktop`。
- 打包：`scripts/package.ps1` 排除列表新增 `electron-data`，`使用说明.txt` 同步。
- 验证：重启后 Electron 主进程 PID 写入 `D:/AgentTest/electron-data/Preferences`（18:08:41），旧 AppData 目录删除后 4 秒内未被重建；后端仍写 `D:/AgentTest/data`（`app.db-shm` 更新），`/api/health` 正常返回 0.3.0。

## 15. 界面前端精进（2026-12-31 晚，v0.3.0 增补）

背景：用户反馈「输入部分缩减太多、和背景融合」「把一切复制类似的做成互动按钮」「调整整体互动交互」「大模型输出不要一下全部跳出」。

### 15.1 用户消息：中性色弱化卡片
- 放弃纯文字行内式，改为右对齐的浅灰蓝卡片：浅色 `--user-bg:#E8EDF5 / --user-border:#D7DFEB / --user-text:#2B3648`，深色 `#222936 / #313B4D / #DDE4F0`；`14px` 正文、`9px 13px` 内边距、`15px 6px 15px 15px` 圆角（右上角指向右侧「你」标签）、无阴影、hover 仅轻微描边/阴影反馈；仍不使用任何强调色，权重低于 AI 白色气泡。
- 右侧「你」标签 22px、中性底与描边，`order:2` 位于卡片右侧；长消息仍按实际渲染两行折叠（`measureUsers` / `-webkit-line-clamp`）。
- 结构：`.user-body > .user-bubble > .user-text`，折叠提示与操作条在卡片下方；新增 `userIn` 入场动画（从右下方轻移淡入）。

### 15.2 复制类操作全部做成互动按钮
- 新增 `components/CopyButton.vue`（`text / label / doneLabel / title / variant=ghost|chip|mini|mini-text`）与 `utils/clipboard.js`（`navigator.clipboard` 失败时回退隐藏 textarea + `execCommand`）。
- 消息操作条：`.msg-actions .act-btn` 图标 + 文字的小圆角按钮（`复制 / 纯文本 / 引用 / 存为工作流` 与用户侧 `复制 / 引用`），常驻可见，hover / active / focus-visible 有反馈，复制成功变绿显示对勾 +「已复制」，1.5s 恢复。
- 覆盖位置：Markdown 代码块（`marked` 渲染器输出内联 SVG + 文案，`onMdClick` 负责切换对勾态）、工具结果所有 `pre`（`res-pre-wrap` 悬浮小按钮：文件内容、stdout/stderr、网页文本、通用文本、存档原文、原始输出）、shell 命令原文、工具结果路径/链接、文件/知识库命中片段、来源引用、压缩阶段摘要、原文存档弹窗、工作区文件预览（内容 + 路径）、知识库检索命中、审计详情、产物预览抽屉路径。
- `AppIcon.vue` 新增 `copy`、`quote` 两个手绘线性图标。

### 15.3 大模型输出：流式渐显（typewriter reveal）
- `sendPrompt` 不再 `assistant.content += token`：分片先追加到 `reveal.raw`，由 `pumpReveal()` 以 `setTimeout(…, 32ms)` 逐帧把 `assistant.content` 更新为前缀；基线约 60 字/秒，积压越大越快（`60 + min(700, backlog*1.6)` 字/秒）；流结束后 `drainReveal()` 等收尾（`850` 字/秒、且每帧至少消化 `backlog/16`，约 10–16 帧补完）再置 `streaming=false`；异常/停止在 `finally` 一次性补齐。
- 解决**根因**：原 `assistant` 是普通对象，直接改 `content` 不触发 Vue 响应式，实际只在其它响应式状态变化时成批刷新；现将 `assistant` 改为 `reactive({...})`，逐帧更新真正生效（实测 33ms 一帧，510 字产生 20+ 个中间帧）。
- 视觉：生成中的 `.bubble.streaming` 带主色柔边 + 光环；流式 `.md.is-streaming > :last-child::after` 末尾显示闪烁光标；工具卡片/新消息仍有入场动画，`prefers-reduced-motion` 下全部关闭。

### 15.4 全局微交互与视觉精进
- 导航项 active 左侧指示条、hover 图标提亮、按压反馈；会话项 hover 内描边 + active 主色描边；卡片 hover 边框变化；配置行/表格行/命中片段/任务产物 hover 反馈；按钮按压位移、主按钮按压光环；主题切换按钮旋转微动效；弹窗淡入 + 上浮缩放入场、抽屉淡入；`focus-visible` 统一焦点环；输入框 hover/focus 描边与光环；`.tool-card` hover/open 状态、chevron 提亮；`prefers-reduced-motion` 下禁用非必要过渡。
- 全局 `styles.css` 末尾新增「v0.3.1 界面精进」分区集中承载上述样式，未改动既有业务逻辑。

### 15.5 验证
- `frontend npm run build` 通过（`index-DIu…js` / `index-CLCYm8O9.css`）。
- 新增 `ui_polish.py`（mock 8133 + 后端 8048）：**27/27** —— 用户卡片底色 `rgb(232,237,245)` 区别于页面底色、1px 边框 / 15px 圆角 / 14px 字号、右对齐且「你」在右侧、长消息折叠；两侧操作按钮图标/文字/常驻可见、用户与 AI 纯文本复制反馈 + 剪贴板一致 + 1.7s 复原；代码块复制图标 +「已复制」+ 剪贴板含 `def add`；工具卡展开后内容复制按钮 + 剪贴板与文件内容一致；流式渐显 21 个中间帧（采样 0,6,15,27,…,510）且单调、流式态出现、结束后内容完整无 streaming 类；深色模式用户卡片 `rgb(34,41,54)` 区别于页面 `rgb(15,17,21)`；7 个其它页面冒烟无控制台错误。
- 旧 `ui_flow_test.py` 回归 **9/9**（预算暂停/继续、高风险无「记住」、拒绝、慢步骤继续），路径已改为 `D:/AgentTest/backend`。

## 16. 面板宽度自由调节（2026-12-31 晚，v0.3 增补）

### 16.1 交互与范围
- 需求：每个主要面板的宽度都能自由拖动调节，调完自动记住（用户确认：拖拽调面板/栏 + 自动记住上次设置）。
- 共 4 处：
  - 左侧导航栏 `.layout > .sidebar`：176–340px，默认 224；
  - 对话页会话列表 `.chat-page > .session-panel`：180–420px，默认 248；
  - 对话页右侧任务面板 `.task-drawer`：300–760px，默认 340，上限函数 `min(760, max(360, 0.62×窗口宽))`；
  - 画布页属性栏 `.canvas-side`：240–560px，默认 300。
- 通用组件 `components/ResizeHandle.vue`：`role="separator"` 的 0 宽拖柄（`::before` 撑出 10px 热区），`side=left|right` 决定面板在拖柄哪侧；Pointer Events + `setPointerCapture` 实时改宽；拖动中给 `body` 加 `.is-resizing`（全局 `col-resize`、禁选文字、iframe 不抢事件）；双击 / `Enter` / `Home` 恢复默认；键盘 `←/→` ±12px、`Shift` ±40px；`aria-valuenow/min/max` 同步。
- 宽度偏好 `utils/layoutPrefs.js`：`usePanelWidth(key, {fallback,min,max})` 返回 `width/setWidth/save/reset`；`localStorage` 键 `agent-layout:<key>`（`sidebar` / `chat-sessions` / `chat-task` / `canvas-side`），读写时按区间夹紧，非法值退回默认，窗口缩放时自动收敛；拖动结束（`dragend`）或键盘调整时保存，复位时清除记忆。
- 视觉：拖柄常驻一枚 4×34px 的细握柄（`--border-strong` 60% 不透明度）提示可拖动；悬停/焦点变主色并拉长，拖动中拉长到 56px；任务抽屉的拖柄贴在其左边缘（绝对定位，`::before` 铺满）；画布页拖柄用 `margin: 0 -7px` 抵消插入 0 宽元素带来的额外 gap。
- 响应式：`<900px` 导航栏固定 68px、会话列表 190px、隐藏拖柄（`!important` 压过内联宽度）；`<1100px` 画布属性栏 100% 宽、隐藏拖柄。

### 16.2 验证
- `npm run build` 通过（`index-DJVU6QXS.js` / `index-B0AHRzxA.css`）。
- 新增 `ui_resize.py`（mock 8133 + 后端 8049）：**36/36** —— 四处面板默认宽、拖动增宽、写入 localStorage、刷新保持、拖到最小/最大夹紧、双击复位并清记忆、方向键 ±12px 且保存、拖动中 `body.is-resizing` / 光标 / 拖柄高亮、松手清理、窄屏 68px 且隐藏拖柄、脏数据 `9999`→340 与非法值 `abc`→默认 248；控制台 0 错误；截图 `after/resize-chat.png`、`after/resize-canvas.png`。

## 17. 工具注册与暴露（2026-12-31 晚，v0.3.1）

### 17.1 问题与目标
v0.3.0 后端能力（文件读写、命令执行、交付物、记忆、计划、批准、上下文治理、知识库）已实现，但 Agent 侧 `bind_tools` 只接了 4 个基础工具（`web_search / http_request / calculator / python_exec`），能力存在却调不到。目标：把 23 个工具按统一 schema 注册并暴露，做到「关掉的工具模型看不到、有副作用的工具必须批准、返回统一可截断可分页」。

### 17.2 注册与描述
- 唯一来源 `app/tools/base.py::_REGISTRY`：`ToolSpec(name, display_name, description, category, args_model, handler, default_enabled, danger, confirm, interactive)`。
- `full_description(spec)` = 说明 + `TOOL_LIMITS[name]`（限制条件与失败 code）+ `RETURN_CONTRACT`；供 LangChain `StructuredTool.from_function(description=..., args_schema=..., coroutine=...)` 使用。
- `spec_out` 补 `full_description / default_enabled / interactive`；`GET /api/tools` 前端仍读原文 `description`。
- `langchain_bridge` 参数校验失败返回 `fail(..., code="invalid_args")` 统一信封，不抛裸异常。

### 17.3 开关、动态加载与默认策略
- KV `tool.enabled.<name>`；`enabled_tool_names(db)` 叠加 `blocked_reason`（`shell_exec` 需「设置 → 命令执行」总开关）。
- 默认开：只读 `fs_read / fs_list / fs_search / kb_search`；默认开但需批准：`fs_write / fs_delete / fs_move / create_artifact`；默认关：`shell_exec`、浏览器五工具。
- 请求 `tools`、系统提示工具清单、`_TOOL_ROLES`、`tools` SSE、审计筛选都从同一份已开启集合派生；未开启工具不进提示，强行调用返回 `unknown_tool`。

### 17.4 浏览器拆分
- `browser` 一个工具拆为 `browser_open / browser_click / browser_type / browser_screenshot / browser_extract` 五个独立工具，各带 args model（`BrowserOpenArgs / BrowserClickArgs / BrowserTypeArgs / BrowserScreenshotArgs / BrowserExtractArgs`），handler 委托 `browser_run(BrowserArgs(action=...), tool="browser_xxx")`。
- 全部 `default_enabled=False, danger=True`；`WRITE_TOOLS` 加入五者，前端 `TOOL_LABELS / TOOL_ICONS / PENDING_LABELS / TOOL_OPTIONS` 同步。
- 打开新域名、新建截图走批准；`ctx is None` 时返回 `approval_required` 而非放行。

### 17.5 批准衔接（覆盖所有副作用）
- 写/删/移动/生成交付物/执行命令/访问新域名/浏览器截图/`python_exec` 写意图，调用前一律 `RunContext.ask(...)`，payload 固定四要素 `permission / method / next_step / how` + `risk` + `remember_key`。
- 低风险可记住：`fs_write:create / fs_write:append / create_artifact:create / browser_screenshot:create`；覆盖 / 删除 / 移动 / 命令 / 新域名高风险不可记住。
- 拒绝返回 `approval_denied / plan_rejected / danger_rejected`；提示词要求换方案或停下，不绕过。
- `python_exec` 新增 `WRITE_INTENT_PATTERNS`：open 写模式、`write_text/to_excel/to_csv/savefig/save`、`os.remove/shutil/subprocess/os.system`、`write/truncate` 等命中即弹 `kind=code_exec, risk=high` 审批。
- `http_request` 访问未批准域名先 `governance.host_approved`，否则 `kind=network, risk=high`；无 ctx 返回 `approval_required`。

### 17.6 统一返回、截断与分页
- `app/tools/result.py`：`ok(summary, data, truncated)` / `fail(message, code, data, truncated)` 输出 `{ok, summary, data, truncated, error, code}`。
- 分页参数 `start_line / max_lines / max_chars`（`fs_read`、`browser_extract`），结果带 `next_start_line / total_lines / start_line / end_line`；字符截断时该行重读；越界 `out_of_range`。
- `calculator / web_search / http_request / python_exec` 全部改为信封返回；`python_exec` 失败带 `stdout/stderr/exit_code`，`code` ∈ `python_unavailable / spawn_failed / timeout / runtime_error`。
- 大结果参与上下文压缩治理（归档 `tool_archives`、原文回看），工作记忆不压缩；调用计入 `usage` 并在回复下方显示本次 / 累计。

### 17.7 计划与工具联动
- `PlanStep(text, tool="")`，`steps: list[str | PlanStep]`（1–15）与 `revise` 同构；`_bad_tool` 校验工具必须已注册且当前可用，否则 `invalid_tool`（校验阶段不弹审批）。
- 审批 `payload` 带 `steps` 与平行 `step_tools`；用户编辑的 `edited.steps` 接受 `str` 或 `{text, tool}`，同样校验工具。
- `session_state._normalize_steps` 保留 `tool`；计划持久化、任务抽屉、工作记忆（「步骤指定工具：xxx」）与 `update_plan` 的 `revise` 都保留；提示词要求执行到该步按指定工具调用，失败走 revise。

### 17.8 验证
- `tools_test.py` **58/58**、`ui_tools.py` **8/8**；回归 `flow_test2.py` 56/56、`gov_test.py` 56/56、`ui_polish.py` 27/27、`ui_resize.py` 36/36、`ui_flow_test.py` 9/9。
- `npm run build` 通过（`index-qFXsGZyu.js` / `index-DoLgQzrS.css`）；截图 `after/tools-page.png`、`after/plan-tool-approval.png`。
- 未做：浏览器 `click / type / screenshot / extract` 的真实站点端到端联调（仅注册、提示一致性、审批路径与 `browser_open` 全链路已验证）。

## 18. 上下文治理 UI 规整（2026-12-31 晚，v0.3.2）

### 18.1 问题
- 上下文条右端用的是左右方向的 `chevron`（收起 `›`、展开被 `rotate(180deg)` 成 `<`），而明细面板是在条下方上下展开，方向不一致。
- 明细关闭按钮（`.icon-btn` 内的 `AppIcon`）没有尺寸规则，SVG 实际渲染为 0×0，看不见也点不到（影响所有 `.icon-btn` 里的 AppIcon）。
- 小字提示碎片化：条上同时挂「估算」「窗口估算」两枚小标签；明细头部再挂「token 为本地估算」「用量参考最近一次 usage」两枚小标签，底部又有长句说明；阈值相同时显示成「达到 80% 自动压缩，80% 变黄，95% 变红」；输入框下方有「复杂度判断会在发送后显示（规则估算）」「累计 token（估算）」和一条较长的页脚，且消耗项带点状下划线。

### 18.2 改动
- `AppIcon.vue` 新增 `chevronDown`（向下箭头）；`.ctx-chev` 默认朝下、`.open` 旋转 180° 朝上，与面板上下展开一致。
- `.icon-btn svg { width: 15px; height: 15px; display: block }`，修复明细、任务抽屉、弹窗等处的 AppIcon 关闭按钮不可见；明细头部加 `上下文明细`（12.5px/600）与关闭按钮。
- 上下文条：`3.1k / 128.0k · 2.4%`，右侧只保留一枚徽标（`ctxEstBadge`：窗口估算 → 「窗口估算」，否则 token 估算 → 「估算」，都为 usage 时不显示），`title` 用 `ctxEstTitle` 写清「窗口按模型名匹配估算，可在设置手动填写真实值；token 按字符本地估算（模型尚未返回 usage）」。
- 明细面板：去掉头部两枚 `est-tag`；底部 `.ctx-detail-note` 用 `ctxDetailNote` 拼成一行（`breakdown_note · 窗口 X 按模型名估算，可在「设置」修改 · 达到 80% 自动压缩并变黄，95% 变红 · 已开启省 token 模式`），阈值相同合并为「自动压缩并变黄」；上方加 1px 分隔线。
- 输入框下方：复杂度只显示后端 `summary`（「复杂度：简单 · 直接回答」），不再追加「规则」小标签；未发送时显示「复杂度：发送后判断」（title 说明按规则估算）；与消耗项之间用一枚 `.meta-sep` 圆点分隔；消耗项去掉常驻点状下划线（保留 `（估算）` 标注，hover 才出现下划线）；预算/速率告警不再重复「（估算）」。
- 页脚提示已整条移除（原「内容由模型生成，请核实重要信息 · 写操作会先确认 · 数据仅保存在本机」）；文件面板底部「点文件真实预览 · 右键…」说明条也一并移除，交互靠控件本身表达。

### 18.3 验证
- `npm run build` 通过（`index-DoAlBgI4.js` / `index-DQX0tPFN.css`）。
- 新增 `ctx_ui_test.py` **24/24**：条文案、单一徽标与 title、箭头为 `chevronDown` 且收起/展开旋转（none ↔ matrix(-1,0,0,-1,0,0)）、面板在条下方展开、`aria-expanded`、四个分项、明细内无 `est-tag`、说明整合且无重复 80%、关闭按钮 15×15 可点并收起、meta 文案与单一分隔点、页脚文案、控制台 0 错误；截图 `ctx-tidy-light.png`、`ctx-tidy-detail.png`、`ctx-tidy-dark.png`。
- 回归：`ui_polish.py` 27/27、`ui_flow_test.py` 9/9、`ui_resize.py` 36/36、`ui_tools.py` 8/8。

## 19. 上下文压缩重做与占用计量（2026-12-31 晚，v0.3.3）

> 完整设计、参数表与验证计划见 `docs/context-compression.md`；本节只记录问题诊断、结论与落地清单。

### 19.1 问题诊断（实测 20 轮对话 + 工具调用）
- **P1 压缩后进度条不动**：`context_snapshot.used` 原先用 `usage.last` 的 `prompt+completion` 累加，且校准条件是 `used_usage + input >= est_total`；同轮多次调用会叠加，压缩后旧 usage 仍大于估算值，`source` 继续为 `usage`，进度条与数字不降。
- **P2 自动压缩几乎不触发**：只看 `pct >= auto_compact_pct`（128k 窗口下约 102k token）与 `pending >= 16` 条兜底；20 轮短对话总计不到 10k，永远走不到，手动压缩又只保留 4 条导致摘要很短。
- **P3 摘要信息量低**：提示词只要求「500 字内概括」，对话稿只有 `role: content`，不带工具名/参数/路径/结论；压缩后模型经常忘记之前读过的文件与未完成步骤。
- **P4 口径混乱**：`breakdown` 有 `tools` 项，但发给模型的历史消息本来就不含 ToolMessage 的工具输出（只保留工具调用文本），占用却把工具输出算进去；`kind=tools` 的归档被计入「节省 token」，与模型上下文无关。
- **P5 同轮无总量上限**：一次回答里连续多次大工具输出（例如两次 9k 字符的 `python_exec` 输出）全部回灌到下一轮模型调用，可能单轮就撑爆窗口。
- **P6 静默丢历史**：`_build_history_lc` 在超过 `HISTORY_LIMIT` 时直接 `kept[-limit:]`，模型不知道自己少了信息，也不提示用户。
- **P7 上下文条过于显眼**：横幅式进度条 + 常驻「3.1k / 128.0k · 2.4%」+ 徽标，每个回合都在抢注意力。
- **P8 工具归档文案误导**：「归档 N 条」显示在「节省 token」语境里，用户以为归档让模型上下文变小。

### 19.2 口径重定义
- `breakdown = {system, summary, history, input}`，四项之和 = 下一次请求的输入 token（本地估算）：`system` 系统提示 + 记忆/知识库块，`summary` 早期摘要（`chat_summaries` 当前行），`history` 近期对话（即将发送给模型的那些消息），`input` 当前输入框草稿。
- `usage.last.last_prompt_tokens` 记录**最后一次**模型调用的输入 token（不再把同轮多次调用相加）；`model_calls` 记录调用次数。
- `context_snapshot.usage_fresh`：`last_prompt_tokens > 0`、非估算、且 `last_asst` 存在且晚于最近一次压缩；满足时 `used = max(est_total, last_prompt_tokens + input_tokens)`、`source = "usage"`，否则回退估算、`source = "estimate"`。压缩一发生，旧 usage 立即作废，下一轮返回后再校准。
- `saved_tokens` 只统计 `kind="turns"`（对话摘要）；`kind="tools"` 的归档归入「原文可回看」，只减小本地存储与界面展示，不再冒充上下文节省。

### 19.3 跨轮压缩（`app/api/chat.py`）
- 触发三条（任一满足，`_prepare_history` 内判定）：`pct >= auto_compact_pct`（默认 80）、`summary + history >= history_soft_cap`（默认 12,000 token，省 token 模式 6,000）、`pending >= 16` 条兜底。
- `keep`：默认 10 条、省 token 6 条、手动压缩 4 条；`HISTORY_LIMIT=60` 仅作异常兜底。
- 摘要：五节结构 `【目标与约束】【已完成与结论】【文件与产物】【未完成与下一步】【工具调用要点】`，≤1200 字（硬上限 `SUMMARY_MAX_CHARS=1600`）；对话稿 `_transcript_entries` 每条用户/助手正文截断 1,200 字，工具调用写成 `· 工具 名称(参数) → 成功/失败：结果摘要`。
- 分块：待压缩对话稿按 14,000 字分块，最多 6 块，逐块调用模型合并（旧摘要作为 `【已有旧摘要】` 输入）；每块成功后才推进 `upto_id`，全部完成后写/更新 `ChatSummary`；空返回或异常抛错、不落库、不阻塞对话。
- 事件记录：`compactions(kind="turns", count, tokens_before, tokens_after, tokens_saved, summary)`，`tokens_before = estimate(旧摘要) + sum(included)`。

### 19.4 同轮裁剪（`app/agent/react.py`）
- `TURN_TOOL_CHARS = 12_000`（省 token 6,000）：`_prune_turn_messages(messages, cap)` 取最后一条 `HumanMessage` 之后的 `ToolMessage`（即本轮 ReAct 迭代产生的工具结果），从新到旧累计字符；最新一条总是保留原文，放不下的较旧结果替换为 `ToolMessage` 信封：`ok("较早的工具结果已省略以节省上下文：{name}（原 N 字符）。摘要：{原文前 220 字}", {"pruned": true, "tool": name, "chars": N})`。
- 仅在 `call_model` 里对发往模型的 `msgs` 做替换，不改 graph state（DB 里的工具卡片、任务抽屉、压缩弹窗仍能看到原文）。
- 配置从 `gov_cfg` 读取并缓存（`_gov_cfg` + `cfg_cache`）。

### 19.5 安全阀
- `_build_history_lc` 超过 `HISTORY_LIMIT` 时不再静默截断：插入 `SystemMessage("【提示】因上下文窗口限制，较早的 N 条消息未发送；如需其中信息请向用户确认，不要臆测。")`。

### 19.6 界面降噪（`ChatView.vue` / `styles.css`）
- 上下文条：透明底、无边框、高 20px、11px 字、3px 轨道（`opacity .5`，hover .8；warn/danger 用 `--warn/--danger`）；常态只显示「上下文 2.4%」，告警时才展开「3.2k / 128.0k · 85.1%」；整条 `title = "上下文占用约 … / … token（…）；窗口估算说明；用量口径。点击查看明细"`。
- 明细面板：标题「上下文明细」12.5px/600 + 立即压缩 + 关闭（`icon-btn` 内 AppIcon 15×15 可见）；分项改为 系统提示 / 早期摘要 / 近期对话 / 当前输入；底部 `ctxDetailNote` 一行（口径 · 窗口估算 · `达到 80% 或历史超过 12.0k token 自动压缩并变黄，95% 变红` · 省 token 模式）。
- 压缩记录：`turns` → 「压缩 N 条早期消息，节省约 X token（估算）」；否则 chip「工具输出归档」+「归档 N 条旧消息里的工具输出（原文可回看）」；压缩弹窗说明两种记录对上下文的不同影响。

### 19.7 验证
- 新增 `compress_test.py` **35/35**（mock 8133 + 后端 8065，数据 `data_compress`）：breakdown 四键与口径、`usage.last.last_prompt_tokens`、大用量下 `source=="usage"`、压缩后回退 `estimate` 且 used 下降、下一轮再校准、历史超 12k 自动压缩（≤12 轮触发、触发轮仅发 system+summary+≤12 条）、五节摘要结构、摘要请求含旧摘要/新对话与字数要求、对话稿含工具行与 `· 工具 fs_read(`、二次压缩带旧摘要、手动压缩保留 4 条、`saved_tokens` 只算 turns、文案区分「已压缩 / 归档 / 工具输出」、同轮两次 9k 输出后最后一次请求旧信封 `pruned: true` 且新结果保留原文、`_build_history_lc` 安全阀提示、小窗口按百分比触发。
- `ctx_ui_test.py` 更新 **26/26**（条文案、无徽标、透明无边框、20px/3px 尺寸、title 口径、箭头向下与展开旋转、四段分项、说明一行、截图 `ctx-quiet-light|detail|dark.png`）。
- 回归：`gov_test.py` 56/56、`flow_test2.py` 56/56、`tools_test.py` 58/58、`ui_polish.py` 27/27、`ui_resize.py` 36/36、`ui_flow_test.py` 9/9、`ui_tools.py` 8/8。
- `npm run build` 通过（`index-CbhPCZg7.css` / `index-K2cpNxPI.js`）。
- 未做：摘要质量的人工盲评（仅断言结构与关键要素）、真实供应商下的 usage 校准端到端（mock 按字符模拟 usage）。

## 20. 打包发布（v0.3.3，2026-12-31 晚）

### 20.1 定位与边界
- 交付形态仍是「源码 + 构建产物 + 安装脚本」的便携 zip（`releases/AgentTest-v<version>.zip`，约 0.8 MB），**不是**安装包 exe：没有做 PyInstaller onedir / electron-builder setup.exe，也没有内嵌 Python 与 Electron。
- 因此目标机需要：Windows 10/11 64 位、Python 3.10–3.13（勾选 Add to PATH）、Node.js 18+（含 npm），首次安装需联网（pip 约 300 MB + Electron 约 270 MB）。包内不含 API Key、对话数据、工作区文件（`data/`、`.venv`、`node_modules`、`electron-data` 均排除）。
- 运行时便携：Electron 用户数据（`electron-data/`）、数据库与工作区（`data/`）、下载（`downloads/`）都落在安装根目录内；后端 `Settings.data_dir` 按 `<root>/backend` 与 `<root>/frontend|desktop` 的布局自动解析到 `<root>/data`，不写 `%APPDATA%`。

### 20.2 本轮修的问题
- **版本号不一致**：`config.py` 与侧栏还写 0.3.0 → 统一为 `0.3.3`（`/api/health` 返回 `version: "0.3.3"`，侧栏 `v0.3.3 · 数据存本机`），打包文件名随 `config.py` 走。
- **安装目录写死 `D:/AgentTest`**：无 D 盘的机器会 robocopy 失败 → 改为 `if exist D:/` 才装到 `D:/AgentTest`，否则在解压目录就地安装；robocopy 排除项补上 `electron-data`。
- **依赖体检只看 4 个包**：改为 import 全部核心包（fastapi/uvicorn/sqlalchemy/pydantic_settings/langgraph/langchain_openai/cryptography/openpyxl/docx/pptx/PIL/pandas/numpy/matplotlib/playwright/pypdf/bs4/reportlab），缺任何一个才重装。
- **国内网络装不上 Electron**：实测默认 `npm install` 卡在 `node install.js` 从 GitHub 下载超过 10 分钟（本机缓存里有 zip 也会卡在校验/下载）。改为默认 `ELECTRON_MIRROR=https://npmmirror.com/mirrors/electron/`（若用户已设该环境变量则尊重用户设置，先 `EM_SAVED` 存原值），镜像拿不到 `electron/dist/electron.exe` 再清回原值走官方源重试；pip 失败后增加清华源 `-i` 重试。
- **打包脚本暂存目录偶发残留**：`Compress-Archive` 结束即删 `_stage_*` 偶发失败（句柄未释放）→ 打包前清理历史 `_stage_*`，打包后删除加 5 次重试，仍失败给出手动删除提示。
- **压缩包内中文文件名**：`Compress-Archive` 写出的中文条目带 UTF-8 标志位（flag `0x800`），Windows 资源管理器 / 7-Zip 正常；Git Bash 自带旧版 `unzip` 会按 CP437 解码显示乱码，属工具问题，不影响 Windows 用户。
- **使用说明**：`scripts/package.ps1` 写入 zip 的 `使用说明.txt` 重写为运行要求 / 安装步骤 / 说明 / 卸载，根目录 `使用说明.txt` 同步。

### 20.3 验证（干净安装模拟）
- 把 `AgentTest-v0.3.3.zip` 解到临时目录，用「就地安装、跳过快捷方式」的副本实际跑 `一键安装.bat --no-start`：**1 分 51 秒**完成（pip 建 venv 装全部依赖约 1 分 40 秒，期间一次 pypi 读超时自动重试成功；Electron 走 npmmirror **3 秒**装完），产物 `backend/.venv`（510 MB）、`desktop/node_modules/electron/dist/electron.exe`（276 MB）、`frontend/dist`（新构建 `index-C0WWeKyN.js` / `index-CbhPCZg7.css`）齐全。
- 用这套全新依赖启动：`server.py` 健康检查 `{"status":"ok","app":"Agent 测试版","version":"0.3.3"}`、首页与静态资源 200、`data/app.db` 自动创建；再以 Electron 方式启动 `desktop`，主进程自行挑端口（60678）拉起后端并加载页面（`/api/sessions` 200），`electron-data/` 落在安装目录内。
- 模拟环境（Electron 进程、后端、临时目录约 800 MB）已清理；未在另一台真实干净机器上跑过（本机已有 Python 3.13 与 Node 22）。

## 21. 图标与界面收尾打磨（2026-12-31 晚，v0.3.4）

### 21.1 图标集（`components/AppIcon.vue`，23 → 45 个）
- 重画：`knowledge`（摊开的书 + 书脊 + 页上两行）、`settings`（三条滑轨 + 圆拨钮，替代原来的竖线刻度）、`chat`（更大圆角 + 圆尾）、`quote`（圆环 + 上翘尾巴的引号，替换不好认的折线）、`move`（小方块 + 右箭头）、`artifact`（包裹盒子，给 `create_artifact` 用）。
- 新增：`browserOpen`（窗口 + 标题栏两点）、`browserClick`（指针）、`browserType`（键盘）、`browserExtract`（正文文档）、`docx` / `pptx` / `xlsx` / `pdf`（交付物按类型区分）。
- 统一画法：圆头圆角、3.4–4 格留白、`chevronDown` 路径保持 `M6.4 9.4 L12 15 L17.6 9.4`（界面测试断言）。
- 图标映射抽到 `utils/icons.js`（`TOOL_ICONS` / `ARTIFACT_ICONS` / `toolIcon()` / `artifactIcon()`），对话工具卡片、任务抽屉、工具页共用；静态校验 39 个引用名全部已定义。

### 21.2 圆润动效（`styles.css` 末尾「图标与动效圆润化」段）
- 两档缓动变量：`--ease-soft: cubic-bezier(0.22, 0.61, 0.36, 1)`、`--ease-spring: cubic-bezier(0.34, 1.42, 0.56, 1)`；除缓动外不改变尺寸与布局。
- 导航：图标 hover `scale(1.09)`、active `scale(1.06)`，左侧色条 `navPill` 从中间长出；按压 `scale(.97)`。
- 主题切换：`App.vue` 用 `<transition name="theme-ico" mode="out-in">` + `:key="theme"`，进入 rotate(-80°) scale(.5) → 0.42s 回弹；hover 旋转 -14°。
- 思考球：`orbSpin` 1.7s `cubic-bezier(.5,.05,.5,.95)`，核心改为 `rotate(45°)` 的圆角矩形（rx 1.7）呼吸 2.2s。
- 工具卡片：`iconBreathe` 通用轻呼吸，按 `data-tool` 覆盖：`web_search/fs_search/kb_search` 扫描、`calculator` 轻晃、`python_exec` 呼吸闪、`http_request/browser_open` 不自转（椭圆经线缩放保留）、`browser_click` 点按、`browser_type` 摆动、`fs_write/create_artifact` 摆动、`fs_move` 滑行、`fs_delete` 轻点、`browser_screenshot` 呼吸闪；柔光 `toolSweep` 拉长到 1.9s。
- 对勾 / 复制：`.ico-check` `icoPop` + 描边绘制；`.act-btn.done svg` / `.copy-btn.done svg` 轻弹。
- 按钮类：`.btn/.icon-btn/.link-btn/.send-btn` 图标 hover 放大或前滑、按压回缩；`ctx-chev` 用 `--ease-soft` 0.18s（保持原界面测试 200ms 内回正）、`tool-chevron` 0.3s 回弹。
- 弹窗 `modalIn` 0.26s `--ease-soft`；toast 进入 0.36s 回弹。全部在 `prefers-reduced-motion` 下关闭。

### 21.3 收尾的「半成品」点
- 下拉框：`.select-wrap` 包一层 + `appearance:none` + CSS 细箭头（`::after` 旋转 45° 的小折角，focus 变主色），覆盖画布 1 个、审计 2 个、设置记忆类型 1 个；不再露出 Windows 原生下拉。
- 复选框：`.check input[type=checkbox]` 自绘（15px、4.6px 圆角、选中主色底 + 伪元素圆角对勾、focus 环），浅/深色一致，替换系统蓝框。
- 开关：`.switch-track/.switch-thumb` 过渡分别 0.26s / 0.32s 回弹。
- 工具页：每条工具前加 30px 图标瓦片（关闭时中性描边、开启时 `--primary-soft` 高亮），行布局 `config-row tool-item` 用 flex-start + 12px 间距。
- 画布：空态改为 `.canvas-empty`（54px 图标瓦片 + 标题「还没有打开的工作流」+ 说明 + 「新建工作流」按钮），工具栏 5 个按钮补图标；空态按钮直接打新建弹窗。
- 拖拽上传：知识库 `.kb-drop` 与工作区 `.upload-drop` 支持 dragover/dragleave/drop，拖入时加 `.over` 高亮并切换文案（「松开即可加入知识库」「松开即可上传到当前目录」），知识库图标临时换成下箭头；上传逻辑抽成 `uploadOne(file)` 供点击与拖拽共用。
- 会话列表删除按钮从「×」字符换成 `AppIcon close`。

### 21.4 验证
- 新增 `ui_polish2.py` **24/24**：8 个导航图标都有形状、缓动变量存在、导航 hover 缩放生效、主题切换过渡类与深浅切换、发送箭头与上下文箭头路径、工具页 23 项都有图标且启用态高亮数与勾选数一致、审计两下拉自绘外框 + 复选框圆角对勾、画布空态/按钮图标/新建弹窗、知识库拖入高亮与真实拖入索引成功、工作区拖入上传成功并入列表、设置记忆下拉外框、会话删除为矢量图标、控制台 0 错误。
- 回归：`ui_polish.py` 27/27、`ui_tools.py` 8/8、`ui_resize.py` 36/36、`ui_flow_test.py` 9/9、`ctx_ui_test.py` 26/26。
- `npm run build` 通过（`index-CcvLW4W4.css` / `index-DcQDNzt1.js` 起，最终构建随 v0.3.4 版本号更新）；截图 `after/polish2-*.png`。
- 未做：待审批卡片 / 思考球 / 工具卡片动效的实际录屏验证（只做了静态样式与层叠检查，最终截图脚本因 mock 场景未触发 `.tool-card.pending` 未成功）。

## §22 应用图标改为黑金星芒（v0.3.5）

### 缘由
v0.3.4 的应用图标是蓝底 + 圆角三角回环 + 菱形中枢，与界面主色同系。用户反馈蓝色调「有半成品测试氛围」，要求换成动画风图标并自己出方案；从五套暖色概念（`docs/icon-concepts/v2/`）中选定 E「黑金星芒」（墨黑底 + 琥珀金四角星 + 虚线圈），再要求「简化、更高级」，遂出三版减法稿（`docs/icon-concepts/v3/`），定稿 V2「主伴星」。

### 定稿造型（V2）
- 底：`rect 2,2 60x60 rx 15.4`，三段斜向渐变 `#2c2431 → #16121c → #09070f`，中心一圈金色径向辉光（0.26 → 0）。
- 主星：四段二次贝塞尔 `M32 13 Q30.02 34.78 51.8 32.8 …`，控制点略越过中心（`k = -0.10`）得到细腰；填充香槟金 `#fff8e0 → #ffdf8e → #f6b646 → #e39a2e`；`feDropShadow` 金色光晕（stdDeviation 1.5 / 0.42）；中心叠 r=9 的 `#fffbe8` 径向高光。
- 伴星：右上 `r 5.6 @ (48.3, 16.9)` 用 `gold2` 渐变并带光晕；左下 `r 3.3 @ (15.9, 49.4)` 透明度 0.82。
- 收边：1.2px 金色描边渐变（左上 0.55 → 中部 0.02 → 右下 0.20）。
- 去掉：整圈虚线圈、两枚散点（这是相对 E 的「减法」）。

### 落到各处
| 位置 | 文件 | 说明 |
|---|---|---|
| 桌面 / 任务栏 / 窗口图标 | `desktop/assets/icon.svg` → `icon-{16..512}.png`、`icon.ico` | `env -u ELECTRON_RUN_AS_NODE electron.exe desktop/scripts/build-icons.js` 重新生成 |
| 浏览器标签 | `frontend/public/favicon.svg` | 同一几何，Vite 构建复制到 `dist/` |
| 侧栏品牌位 | `frontend/src/components/BrandMark.vue` | 同一几何 + 三段轻动效（主星 5.2s 呼吸、核心高光同周期、伴星 3.8s 错峰闪烁；`prefers-reduced-motion` 关闭）；`.brand-mark` 投影由蓝改为暖金 `rgba(120,82,24,.34)` |

### 验证
- `build-icons.js` 输出 16–512px PNG 与 ico，`icon-256.png` 目视正确。
- `npm run build` 通过，`dist/favicon.svg` 为新几何。
- `ui_polish2.py` 24/24 通过，截图确认侧栏品牌位与页脚 `v0.3.5` 正常。
- 版本号 `backend/app/core/config.py` 与 `App.vue` 同步升到 0.3.5，重打 `releases/AgentTest-v0.3.5.zip`。

---

## 本地视觉工具 vision_emotion（毕业设计视觉模块接入，2027-01-01）

> 来源：豆包侧独立完成的「视觉处理模块」（`D:/Doubao/毕业设计选题/vision/`，表情识别 MobileNetV3-Small @ FER2013，测试集 acc 68.96% / macro-F1 69.06%）按 `AgentStudio接入方案.md` 嫁接到本工程。

- **资产位置**：模型随仓库放在 `backend/assets/vision/`（`emotion_mobilenetv3.onnx`、`yunet.onnx`），随 backend 一起打包；可用 `AGENT_VISION_MODEL_DIR` 覆盖，缺失时回退到 `<data>/models/vision/`。
- **依赖与模型**：运行时不再依赖 PyTorch——`scripts/export_vision_emotion.py` 将 `best.pt` 导出为 `backend/assets/vision/emotion_mobilenetv3.onnx`（与 torch 输出最大误差 1.4e-5）；人脸检测用 `yunet.onnx`（OpenCV `FaceDetectorYN`，letterbox 640、阈值 0.7）。新增依赖 `opencv-python-headless`、`onnxruntime`（requirements.txt）。
- **推理层** `backend/app/core/vision_emotion.py`：`model_status()` / `analyze_image()` / `analyze_array()`；中文路径用 `np.fromfile + cv2.imdecode`，ONNX 模型非 ASCII 路径先复制到临时目录（绕过 OpenCV C++ ONNX 读取器限制）；缺失依赖或模型抛 `EmotionUnavailable(code=deps_missing|no_model|model_error)`；结果带 7 类概率、Top3、框与摘要。
- **工具层** `backend/app/tools/vision_tool.py`（注册名 `vision_emotion`，category=`vision`，默认开启、只读）：入参 `image`（授权目录内路径，走 `resolve_in_roots`）与 `save_annotated`（存到工作区 `.agent/vision/` 并登记产物）；返回统一信封，失败码 `path_denied / invalid_args / deps_missing / no_model / model_error`。
- **接入既有机制**：`tools/__init__.py` 导入即注册、`base.TOOL_LIMITS` 写入边界与失败码、`agent/prompts.py` 的 `_TOOL_ROLES` 与「【本地视觉识别】」段落（与 qwen4-max 视觉模型分工：表情用本地小模型，语义/界面理解用视觉模型）、`core/selector.py` 新增 `vision_local` 方向规则（触发词 表情 / 人脸 / 什么情绪 / 什么表情 等）。
- **前端**：工具页新增「视觉识别」分类与 `eye` 图标；前端已重建并同步运行实例 dist。
- **验证**：3 张演示图 happy→开心 1.00、neutral→中性 1.00、sad→中性 0.69（悲伤↔中性的已知难点）；`tests/smoke_test.py` 新增 4 项（注册/识别/标注图/越界拦截），全量 166/166 通过。
