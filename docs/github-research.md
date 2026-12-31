# GitHub 调研：可复用的框架与技能（2026-12-31）

> 数据来自 GitHub REST API 实测（`/search/repositories`、`/repos/{owner}/{repo}`、`/contents`），
> 星标数为查询时刻的值。用途：给「Agent 测试版」选型，避免重复造轮子。

## 1. 结论速览

| 用途 | 选型 | 仓库 | 星标 | 许可证 | 最后推送 | 何时用 |
|---|---|---|---|---|---|---|
| 编排引擎 | **LangGraph 1.3.6** | `langchain-ai/langgraph` | 47.0k | MIT | 2026-12-31 | M1 起，M2 用于 ReAct 循环 |
| 基础组件 | **LangChain Core 1.9.8** | `langchain-ai/langchain` | 151.4k | MIT | 2026-12-31 | 已用（messages / tools / ChatOpenAI） |
| 文档解析 → Markdown | **MarkItDown** | `microsoft/markitdown` | 205.7k | MIT | 2026-12-14 | M3 知识库入库（PDF/DOCX/PPTX/XLSX/HTML） |
| 本地向量化 | **fastembed** | `qdrant/fastembed` | 3.4k | Apache-2.0 | 2026-12-30 | M3 本地 BGE 中文小模型（ONNX，免 torch） |
| 向量库 | **Chroma** | `chroma-core/chroma` | 30.0k | Apache-2.0 | 2026-12-25 | M3 本地持久化检索 |
| 工作流画布 | **@vue-flow/core 1.48.2** | `bcakmakoglu/vue-flow`（已并入 xyflow） | 6.9k | MIT | 2026-11-17 | M5 画布（Vue 3 原生，节点/连线/缩放） |
| 技能规范 | **Agent Skills（SKILL.md）** | `anthropics/skills` | 213.9k | 见仓库 | 2026-12-22 | M4 技能/模板包格式 |
| MCP 协议 | **MCP Python SDK** | `modelcontextprotocol/python-sdk` | 25.3k | MIT | 2026-12-23 | M6 之后接外部 MCP 工具 |
| 搜索（免 key） | 必应中国 HTML 解析 | —（自研，bs4 4.15） | — | — | — | M2 已实测：10 条可解析，360 兜底 |

## 2. 参考架构（不直接依赖，抄设计）

| 项目 | 星标 | 值得抄的点 |
|---|---|---|
| `bytedance/deer-flow` | 87.9k | SuperAgent 结构：skills / subagents / memory / sandbox 分层；工具与会话状态如何拆 |
| `Mintplex-Labs/anything-llm` | 69.8k | Electron 桌面端 + 本地 RAG 的产品形态、首次引导、模型供应商管理 |
| `langgenius/dify` | 164.0k | 工作流 DSL（节点/边/变量引用）与「模板 → 画布」的数据模型 |
| `langflow-ai/langflow` | 157.6k | 画布交互与节点端口约定（v1 JSON） |
| `FlowiseAI/Flowise` | 55.6k | 轻量画布 + 对话调试同屏 |
| `assafelovic/gpt-researcher` | 31.4k | 多搜索源降级、引用编号与来源列表的输出格式 |

> 这几个都是整套平台，不打进安装包（体积/复杂度），只借鉴数据结构与交互。

## 3. 技能（Skills）

`anthropics/skills` 仓库结构：`skills/<name>/SKILL.md` + 可选 `scripts/`、`references/`、`templates/`。
`SKILL.md` 用 YAML frontmatter 声明 `name` / `description`，正文是给模型的操作说明，
脚本路径相对技能目录（例：`skills/docx/SKILL.md` → `license: Complete terms in LICENSE.txt`）。

仓库内现有技能（实测目录列表）：
`docx`、`pdf`、`pptx`、`xlsx`、`mcp-builder`、`skill-creator`、`webapp-testing`、`doc-coauthoring`、
`frontend-design`、`canvas-design`、`theme-factory`、`web-artifacts-builder`、`brand-guidelines`、
`internal-comms`、`slack-gif-creator`、`algorithmic-art`、`academy-guide`、`claude-api`、`discernment-nudge`。

**采纳方式**：平台「技能」= 一个目录，含 `SKILL.md`（同款 frontmatter）+ 可选附件；
对话时只把 `name/description` 放进系统提示，命中后按需加载正文（渐进披露）。
上面这批技能依赖「文件读写 + 代码执行」工具，要等 M3/M4 的工具补齐后直接拷进 `backend/app/skills/` 即可用。

## 4. 本轮已落地（M2）

- 安装 `langgraph 1.3.6`、`beautifulsoup4 4.15.0`（已在 `backend/requirements.txt`）。
- 编排：`StateGraph(MessagesState)` + 自写 agent 节点 + `ToolNode`，流式用
  `astream(stream_mode=["messages","updates"])` 同时拿 token 和工具调用事件。
- 搜索：`cn.bing.com/search` 解析 `li.b_algo`（h2 a / .b_caption p），360 兜底；Tavily 留作可选项。
- 内置工具：`web_search` / `calculator` / `python_exec` / `http_request`，开关存库（`app_settings` 表）。
