"""侧边「配置小助手」专用工具：只读诊断 + 审批后改配置。

安全约束：
- 不接受 API Key 作为工具参数（避免明文 Key 落入对话消息与审批记录）；
- 所有写操作先弹审批卡片，用户批准后执行；
- 复用核心 setup 逻辑，与设置页、场景一键配置完全一致。
"""

from __future__ import annotations

import json
from typing import Any

from pydantic import BaseModel, Field

from app.core import kb, mcp, setup as setup_core
from app.core.context import current_ctx
from app.core.workspace import get_shell_config, save_shell_config
from app.db.session import SessionLocal
from app.tools.base import ToolSpec, register
from app.tools.result import fail, ok

SETUP_CATEGORY = "setup"


class EmptyIn(BaseModel):
    pass


class ScenarioIn(BaseModel):
    key: str = Field(description="场景 key：document_qa / desktop / dev / mcp")
    options: dict[str, Any] = Field(default_factory=dict, description="场景附加参数，如 template、dir、api_key")


class ModelIn(BaseModel):
    kind: str = Field(description="模型类型：embedding / vision")
    model: str = Field(default="", description="可选，指定预设模型名；留空按主模型供应商自动匹配")
    base_url: str = Field(default="", description="可选，指定 Base URL；留空按主模型供应商自动匹配")


class ToolToggleIn(BaseModel):
    name: str = Field(description="工具名，如 desktop_screenshot、shell_exec、kb_search")
    enabled: bool = Field(description="true 开启，false 关闭")


class McpIn(BaseModel):
    template: str = Field(default="filesystem", description="模板 key：filesystem / fetch / git / sqlite / sequential_thinking")
    dir: str = Field(default="", description="文件系统或 Git 模板需要的目录绝对路径")
    db: str = Field(default="", description="SQLite 模板需要的数据库路径")
    trusted: bool = Field(default=True, description="是否标记为信任（信任后调用不再每次弹卡片）")


class KbIn(BaseModel):
    action: str = Field(description="操作：status / import / rebuild / search")
    path: str = Field(default="", description="import 时的工作区相对路径")
    query: str = Field(default="", description="search 时的查询词")


class GuideIn(BaseModel):
    topic: str = Field(description="问题主题：start / kb / desktop / mcp / shell / approval / privacy")


async def _confirm(title: str, summary: str, action: str, detail: dict[str, Any], risk: str = "medium") -> bool:
    ctx = current_ctx()
    if ctx is None:
        return False
    decision = await ctx.ask(
        kind="setup_change",
        title=title,
        summary=summary,
        payload={"action": action, "detail": detail},
        permission="修改本机配置",
        method=action,
        next_step=title,
        how="批准后生效，可在「设置」或「工具」页随时改回",
        risk=risk,
        timeout=300.0,
    )
    return decision.get("decision") == "approve"


async def _status(_args) -> str:
    async with SessionLocal() as db:
        st = await setup_core.full_status(db)
    lines = [
        f"主模型：{st['chat']['model'] if st['chat'] else '未配置'}",
        f"向量模型：{st['embedding']['model'] if st['embedding'] else '未配置'}（知识库 {st['kb_docs']} 份文档 / {st['kb_chunks']} 片段，已向量化 {st['kb_covered']}）",
        f"视觉模型：{st['vision']['model'] if st['vision'] else '未配置'}",
        f"命令执行：{'已开启' if st['shell_enabled'] else '关闭'}；桌面工具：{sum(1 for v in st['desktop_enabled'].values() if v)}/4 开启",
        f"MCP 服务器：{st['mcp_count']} 个（已连接 {st['mcp_connected']}）",
        "场景状态：" + "；".join(f"{s['title']}{'✓' if s['ready'] else '…'}" for s in st["scenarios"]),
    ]
    compact = {
        "onboarding_done": st["onboarding_done"],
        "chat": st["chat"],
        "embedding": st["embedding"],
        "vision": st["vision"],
        "kb_docs": st["kb_docs"],
        "shell_enabled": st["shell_enabled"],
        "mcp_count": st["mcp_count"],
        "scenarios": [{"key": s["key"], "title": s["title"], "ready": s["ready"], "hint": s["hint"]} for s in st["scenarios"]],
    }
    return ok("\n".join(lines), compact)


async def _apply_scenario(args: ScenarioIn) -> str:
    async with SessionLocal() as db:
        st = await setup_core.full_status(db)
        meta = next((s for s in st["scenarios"] if s["key"] == args.key), None)
        if meta is None:
            return fail(f"未知场景：{args.key}", code="unknown_scenario")
        if "api_key" in args.options:
            return fail("出于安全，API Key 不能通过对话传递；请在「设置 → 添加模型」里填写，或让我借用已有主模型的 Key", code="key_in_chat_forbidden")
        safe_opts = dict(args.options)
        if not await _confirm(
            f"一键配置：{meta['title']}",
            meta["desc"],
            "setup_apply_scenario",
            {"key": args.key, "options": safe_opts},
        ):
            return fail("用户拒绝了该配置", code="approval_denied")
        res = await setup_core.apply_scenario(db, args.key, args.options)
    parts = []
    if res["actions"]:
        parts.append("已完成：" + "；".join(res["actions"]))
    if res["warnings"]:
        parts.append("注意：" + "；".join(res["warnings"]))
    return ok("\n".join(parts) or "没有需要变更的项目", res)


async def _setup_model(args: ModelIn) -> str:
    if args.kind not in ("embedding", "vision"):
        return fail("只能自动创建向量模型（embedding）或视觉模型（vision）；对话模型请在「设置 → 添加模型」里填写 Key", code="invalid_kind")
    title = "自动创建向量模型" if args.kind == "embedding" else "自动创建视觉模型"
    async with SessionLocal() as db:
        existing = await setup_core.default_model(db, args.kind)
        if existing is not None:
            return ok(f"已有{title}：{existing.name}（{existing.model}），无需重复创建", {"id": existing.id, "model": existing.model})
        chat = await setup_core.default_model(db, "chat")
        if chat is None or not chat.api_key_enc:
            return fail("还没有配置主模型 API Key。出于安全，API Key 不能通过对话传递，请先在「设置」或首次引导页填写", code="missing_key")
        if not await _confirm(
            title,
            f"将借用主模型 {chat.name} 的 API Key，按同供应商预设创建 {args.kind} 模型",
            "setup_model",
            {"kind": args.kind, "model": args.model or "自动匹配", "base_url": args.base_url or "自动匹配"},
        ):
            return fail("用户拒绝了该配置", code="approval_denied")
        res = await setup_core.ensure_kind_model(
            db, args.kind, preset_model=args.model, preset_base_url=args.base_url
        )
    if not res["ok"]:
        return fail(res["note"], code="model_test_failed", data=res)
    return ok(f"{title}成功：{res['model']}（{res['note']}）", res)


async def _setup_tool(args: ToolToggleIn) -> str:
    from app.tools.base import get_spec

    spec = get_spec(args.name)
    if spec is None or spec.category == SETUP_CATEGORY:
        return fail(f"工具不存在或不可由此配置：{args.name}", code="unknown_tool")
    if not await _confirm(
        f"{'开启' if args.enabled else '关闭'}工具 {spec.display_name}",
        f"工具名：{args.name}",
        "setup_tool",
        {"name": args.name, "enabled": args.enabled},
    ):
        return fail("用户拒绝了该变更", code="approval_denied")
    async with SessionLocal() as db:
        await setup_core.set_tool_enabled(db, args.name, args.enabled)
        extra = ""
        if args.name == "shell_exec":
            cfg = await save_shell_config(args.enabled, (await get_shell_config(db))["allowlist"])
            extra = f"（命令执行总开关已同步为{'开启' if cfg['enabled'] else '关闭'}）"
    return ok(f"已{'开启' if args.enabled else '关闭'} {args.name}{extra}", {"name": args.name, "enabled": args.enabled})


async def _setup_mcp(args: McpIn) -> str:
    tpl = next((t for t in setup_core.MCP_TEMPLATES if t["key"] == args.template), None)
    if tpl is None:
        return fail(f"未知 MCP 模板：{args.template}。可选：" + ", ".join(t["key"] for t in setup_core.MCP_TEMPLATES), code="unknown_template")
    argv = list(tpl["args"])
    vals = {"dir": args.dir.strip(), "db": args.db.strip()}
    for need in tpl["needs"]:
        if not vals.get(need):
            return fail(f"模板 {tpl['name']} 需要参数 {need}，请向用户询问后重试", code="missing_arg")
    argv = [a.format(**vals) if "{" in a else a for a in argv]
    if not await _confirm(
        f"接入 MCP：{tpl['name']}",
        f"启动命令：{tpl['command']} {' '.join(argv)}",
        "setup_mcp",
        {"template": tpl["key"], "command": tpl["command"], "args": argv, "trusted": args.trusted},
    ):
        return fail("用户拒绝了该变更", code="approval_denied")
    async with SessionLocal() as db:
        servers = await mcp.load_servers(db)
        cfg = next((s for s in servers if s["command"] == tpl["command"] and s["args"] == argv), None)
        if cfg is None:
            cfg = await mcp.create_server(db, {
                "name": tpl["name"], "command": tpl["command"], "args": argv,
                "enabled": True, "trusted": args.trusted,
            })
        try:
            res = await mcp.test_server(db, cfg)
            if res.get("ok"):
                await mcp.sync_mcp_tools(db)
            return ok(
                f"MCP「{tpl['name']}」已接入，连接{'成功' if res.get('ok') else '失败'}：" + str(res.get("error") or f"同步 {res.get('tool_count', 0)} 个工具"),
                {"server": cfg["id"], "result": res},
            )
        except Exception as exc:  # noqa: BLE001
            return fail(f"MCP 连接测试失败：{str(exc)[:200]}", code="mcp_connect_failed")


async def _setup_kb(args: KbIn) -> str:
    act = args.action
    if act == "status":
        docs = await kb.list_documents()
        st = await kb.embeddings_status()
        return ok(f"知识库 {len(docs)} 份文档，{st.get('total', 0)} 个片段，已向量化 {st.get('covered', 0)} 个", {"documents": len(docs), **st})
    if act == "search":
        if not args.query.strip():
            return fail("请提供检索关键词", code="missing_arg")
        hits = await kb.search(args.query.strip(), top_k=4)
        text = "\n".join(f"[{i+1}] {h.get('doc_name') or h.get('title') or ''}: {str(h.get('text', ''))[:200]}" for i, h in enumerate(hits))
        return ok(text or "没有命中片段", {"count": len(hits)})
    if act == "import":
        if not await _confirm("导入工作区文件到知识库", f"相对路径：{args.path}", "setup_kb_import", {"path": args.path}):
            return fail("用户拒绝了该操作", code="approval_denied")
        from app.core.workspace import load_roots, resolve_in_roots, WorkspaceError
        from app.core.extract import extract_document
        from app.core.config import settings as app_settings

        try:
            root, roots = await load_roots()
            target = resolve_in_roots(args.path, roots, must_exist=True)
        except WorkspaceError as exc:
            return fail(str(exc), code="path_denied")
        doc = extract_document(target, max_rows=200)
        res = await kb.index_document(target.name, doc["text"][:600_000], source=f"workspace:{args.path}", size=target.stat().st_size)
        return ok(f"已索引 {res['name']}（{res['chunk_count']} 个片段）", res)
    if act == "rebuild":
        st = await kb.embeddings_status()
        if not st.get("configured"):
            return fail("尚未配置向量模型，可先让我一键配置「文档问答更准确」", code="no_embedding_model")
        if not await _confirm("重建知识库向量索引", f"为 {st.get('total', 0)} 个片段生成向量", "setup_kb_rebuild", {"total": st.get("total", 0)}):
            return fail("用户拒绝了该操作", code="approval_denied")
        res = await kb.rebuild_embeddings()
        return ok(f"已重建向量索引：{res.get('embedded', 0)}/{res.get('total', 0)} 个片段", res)
    return fail("未知操作，支持 status / import / rebuild / search", code="invalid_action")


GUIDES = {
    "start": "第一次使用只需 3 步：① 在「设置 → 添加模型」选一个国内供应商预设并填 API Key（也可以点右下角悬浮助手让我帮你检查）；② 开始对话；③ 按需点「一键场景」开启文档问答、桌面操作或命令执行。",
    "kb": "知识库检索走本地 BM25 + 向量混合检索。想更准：先让助手一键配置「文档问答更准确」（自动借用同供应商 Key 建向量模型并重建索引），再上传文档。没有向量模型时也能用，只是自动退化为关键词检索。",
    "desktop": "桌面操作需要：① 视觉模型（可在场景里自动借用同供应商 Key 创建）；② 开启 4 个桌面工具。开启后 Agent 能截屏、读窗口元素树、用鼠标键盘操作；每次输入动作都会弹确认卡片，鼠标甩到左上角可紧急制动。",
    "mcp": "MCP 用来接入第三方工具。不用手写命令，直接说「帮我接文件系统 MCP」并告诉我目录，我会从模板填好参数、创建、连接测试并同步工具；需要本机有 npx 或 uvx。",
    "shell": "命令执行已合并为一个开关：在「设置 → 命令执行」打开并保存即同时开启工具，不必再去「工具」页。白名单只填命令名（git / python / npm / node），危险命令会被直接拒绝，每条命令执行前仍会弹卡片。",
    "approval": "写文件、删除、执行命令、桌面输入、未信任 MCP 都会先弹确认卡片，可查看权限/方式/下一步/怎么做，低风险操作可在本会话内记住，覆盖与删除等高风险操作每次必问。",
    "privacy": "对话、文件、文档、产物和加密后的 API Key 全部保存在本机；只有调用你配置的模型接口或主动联网时才访问外网。",
}


async def _guide(args: GuideIn) -> str:
    text = GUIDES.get(args.topic)
    if text is None:
        return fail("未知主题：" + args.topic + "；可选：" + ", ".join(GUIDES), code="unknown_topic")
    return ok(text, {"topic": args.topic})


def register_setup_tools() -> None:
    specs = [
        ToolSpec(
            name="setup_status",
            display_name="查看配置状态",
            description="读取当前模型、向量/视觉配置、知识库、工具开关、MCP 与 4 个一键场景的就绪状态。用户问「现在配好了吗」「为什么没生效」时先调用它。",
            category=SETUP_CATEGORY,
            args_model=EmptyIn,
            handler=_status,
            default_enabled=True,
        ),
        ToolSpec(
            name="setup_apply_scenario",
            display_name="一键配置场景",
            description="按用户目的直接完成一整组配置：document_qa（文档问答+混合检索）、desktop（桌面操作）、dev（命令与 Python 执行）、mcp（接外部工具）。会先弹审批卡片，用户批准后才执行。",
            category=SETUP_CATEGORY,
            args_model=ScenarioIn,
            handler=_apply_scenario,
            default_enabled=True,
        ),
        ToolSpec(
            name="setup_model",
            display_name="自动创建同类模型",
            description="当已有主模型 API Key 时，自动借用同供应商 Key 创建向量模型（embedding）或视觉模型（vision）并测试连通。不能接收 API Key；用户没填 Key 时请引导其到设置页填写。",
            category=SETUP_CATEGORY,
            args_model=ModelIn,
            handler=_setup_model,
            default_enabled=True,
        ),
        ToolSpec(
            name="setup_tool",
            display_name="开关工具",
            description="按名称开启或关闭一个内置工具（如 kb_search、desktop_screenshot、shell_exec、python_exec）。开启 shell_exec 会同步打开命令执行总开关。",
            category=SETUP_CATEGORY,
            args_model=ToolToggleIn,
            handler=_setup_tool,
            default_enabled=True,
        ),
        ToolSpec(
            name="setup_mcp",
            display_name="接入 MCP 模板",
            description="从常用模板（filesystem / fetch / git / sqlite / sequential_thinking）自动填好命令与参数，创建 MCP 服务器、测试连接并同步工具。缺少 dir/db 参数时先向用户询问。",
            category=SETUP_CATEGORY,
            args_model=McpIn,
            handler=_setup_mcp,
            default_enabled=True,
        ),
        ToolSpec(
            name="setup_kb",
            display_name="知识库操作",
            description="查看知识库状态（status）、从工作区导入文档（import）、重建向量索引（rebuild）、检索测试（search）。",
            category=SETUP_CATEGORY,
            args_model=KbIn,
            handler=_setup_kb,
            default_enabled=True,
        ),
        ToolSpec(
            name="setup_guide",
            display_name="使用说明答疑",
            description="回答新手常见问题：start / kb / desktop / mcp / shell / approval / privacy。返回简洁准确的操作说明，适合先查再答复。",
            category=SETUP_CATEGORY,
            args_model=GuideIn,
            handler=_guide,
            default_enabled=True,
        ),
    ]
    for spec in specs:
        if not __import__("app.tools.base", fromlist=["get_spec"]).get_spec(spec.name):
            register(spec)
