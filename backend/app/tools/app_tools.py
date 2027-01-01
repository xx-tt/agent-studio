"""侧边悬浮「应用助手」专用工具：在软件内部带路、改设置、建对象。

与 setup_tools 共用审批闸门（setup_* 前缀让助手白名单自动放行），
所有写操作先弹卡片，用户批准后落地；只读查询不打扰用户。
"""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy import select, update

from app.core import kb, setup as setup_core, skills as skills_core
from app.db.models import ModelConfig, Skill, Workflow
from app.db.session import SessionLocal
from app.tools.base import ToolSpec, register
from app.tools.result import fail, ok
from app.tools.setup_tools import _confirm, SETUP_CATEGORY

# ---------------------------------------------------------------------------
# 界面导航表：关键词 → (路由, 区块 anchor, 展示名)
# ---------------------------------------------------------------------------

NAV_TARGETS: list[tuple[tuple[str, ...], str, str, str]] = [
    (("添加模型", "新增模型", "预设", "供应商预设"), "/settings", "add-model", "设置 → 添加模型"),
    (("切换模型", "默认模型", "模型供应商", "模型列表", "模型配置", "换模型", "api key", "apikey", "密钥", "模型"), "/settings", "models", "设置 → 模型供应商"),
    (("命令执行", "shell", "白名单", "允许的命令"), "/settings", "shell", "设置 → 命令执行"),
    (("mcp", "外部工具", "服务器"), "/settings", "mcp", "设置 → MCP 服务器"),
    (("长期记忆", "记忆"), "/settings", "memory", "设置 → 长期记忆"),
    (("向量", "嵌入", "embedding"), "/settings", "models", "设置 → 模型供应商（向量模型）"),
    (("视觉模型", "截屏模型"), "/settings", "models", "设置 → 模型供应商（视觉模型）"),
    (("技能", "skill", "提示词技能", "代码技能"), "/skills", "skills", "技能"),
    (("画布", "节点", "连线"), "/workflows", "canvas", "工作流 → 画布视图"),
    (("工作流", "流程", "workflow"), "/workflows", "workflows", "工作流"),
    (("上传文档", "上传文件", "知识库", "文档问答", "rag", "检索"), "/knowledge", "kb-upload", "知识库"),
    (("工具开关", "工具页", "开启工具", "桌面工具", "工具"), "/tools", "tools", "工具"),
    (("审计", "日志", "审批记录", "历史记录"), "/audit", "audit", "审计"),
    (("工作区", "授权目录", "文件"), "/workspace", "workspace", "工作区"),
    (("对话", "聊天", "会话"), "/chat", "chat", "对话"),
]


def _ui(route: str, anchor: str, label: str) -> dict[str, Any]:
    return {"route": route, "anchor": anchor, "label": label}


def _find_nav(text: str) -> tuple[str, str, str] | None:
    q = (text or "").strip().lower()
    if not q:
        return None
    best: tuple[int, str, str, str] | None = None
    for keys, route, anchor, label in NAV_TARGETS:
        for k in keys:
            if k in q:
                score = len(k)
                if best is None or score > best[0]:
                    best = (score, route, anchor, label)
    if best is None:
        # 兜底：关键词反向包含用户输入（如「设置」）
        for keys, route, anchor, label in NAV_TARGETS:
            if any(q in k for k in keys if len(q) >= 2):
                return route, anchor, label
        return None
    return best[1], best[2], best[3]


def _no_secret(obj: Any) -> bool:
    """禁止通过对话传递 API Key 或把明文 Key 写进技能/工作流内容。"""
    if isinstance(obj, dict):
        for k, v in obj.items():
            if "api_key" in str(k).lower() or "secret" in str(k).lower():
                return False
            if not _no_secret(v):
                return False
    elif isinstance(obj, (list, tuple)):
        return all(_no_secret(v) for v in obj)
    elif isinstance(obj, str):
        if re.search(r"sk-[A-Za-z0-9_\-]{12,}", obj):
            return False
    return True


class NavigateIn(BaseModel):
    target: str = Field(description="用户想找的界面或功能名，如「切换模型」「搭建技能的地方」「知识库」「MCP」")
    reason: str = Field(default="", description="可选，用户想在那里做什么")


class ListIn(BaseModel):
    what: str = Field(description="盘点对象：models / skills / workflows / documents / tools / mcp")


class SwitchModelIn(BaseModel):
    query: str = Field(description="用户要切换到的模型名、配置名或模型 ID，如「qwen3.5-plus」「DeepSeek」")
    kind: str = Field(default="", description="可选，限定模型类型 chat / embedding / vision；留空自动按匹配结果判断")


class SkillIn(BaseModel):
    action: str = Field(default="create", description="操作：create / list / update / toggle")
    name: str = Field(default="", description="技能名称（create 必填）")
    description: str = Field(default="", description="一句话说明技能用途")
    kind: str = Field(default="prompt", description="技能类型：prompt（提示词模板）或 code（Python 代码）")
    prompt: str = Field(default="", description="prompt 技能的步骤做法模板，至少 8 字")
    code: str = Field(default="", description="code 技能代码，需定义 run(args) 函数")
    params: list[str] = Field(default_factory=list, description="参数名列表，如 ['主题', '字数']")
    tools: list[str] = Field(default_factory=list, description="该技能可调用的工具名列表")
    skill_id: str = Field(default="", description="update / toggle 时的技能 ID")
    enabled: bool | None = Field(default=None, description="toggle 时指定启用或停用")


class WorkflowIn2(BaseModel):
    action: str = Field(default="create", description="操作：create / list / update")
    name: str = Field(default="", description="工作流名称（create 必填）")
    description: str = Field(default="", description="一句话说明输入、做法与产出")
    steps: list[str] = Field(default_factory=list, description="按顺序执行的步骤列表，支持 {参数} 与 {参数=默认值} 模板")
    params: list[str] = Field(default_factory=list, description="运行前需要填写的参数名")
    tools: list[str] = Field(default_factory=list, description="允许使用的工具名列表")
    workflow_id: str = Field(default="", description="update 时的工作流 ID")


class KbSetupIn(BaseModel):
    action: str = Field(description="操作：status / import / rebuild / search / guide")
    path: str = Field(default="", description="import 时的工作区相对路径（或授权目录内的文件路径）")
    query: str = Field(default="", description="search 时的检索关键词")
    name: str = Field(default="", description="可选，指定导入后的文档名")


# ---------------------------------------------------------------------------
# 1. 带路与定位
# ---------------------------------------------------------------------------

async def _navigate(args: NavigateIn) -> str:
    hit = _find_nav(args.target)
    if hit is None:
        return fail(
            "没找到对应的界面。可选：模型供应商 / 添加模型 / 命令执行 / MCP / 技能 / 工作流 / 画布 / 知识库 / 工具 / 审计 / 工作区 / 对话",
            code="unknown_target",
        )
    route, anchor, label = hit
    return ok(
        f"已为你定位到「{label}」，界面会自动跳转并高亮该区域。",
        {"ui": _ui(route, anchor, label), "label": label},
    )


# ---------------------------------------------------------------------------
# 2. 盘点软件内已有对象
# ---------------------------------------------------------------------------

async def _list_items(args: ListIn) -> str:
    what = args.what.strip().lower()
    if what == "models":
        async with SessionLocal() as db:
            rows = (await db.execute(select(ModelConfig).order_by(ModelConfig.id))).scalars().all()
        items = [
            {"id": r.id, "name": r.name, "model": r.model, "kind": r.kind,
             "is_default": bool(r.is_default), "has_key": bool(r.api_key_enc)}
            for r in rows
        ]
        text = "\n".join(
            f"{i['id']}. {i['name']} · {i['model']} [{i['kind']}]{'（默认）' if i['is_default'] else ''}{'' if i['has_key'] else '（未填 Key）'}"
            for i in items
        ) or "还没有配置任何模型"
        return ok(text, {"items": items, "ui": _ui("/settings", "models", "设置 → 模型供应商")})
    if what == "skills":
        async with SessionLocal() as db:
            rows = (await db.execute(select(Skill).order_by(Skill.id))).scalars().all()
        items = [{"id": r.id, "name": r.name, "kind": r.kind, "enabled": bool(r.enabled), "description": r.description} for r in rows]
        text = "\n".join(f"{i['name']} [{i['kind']}]{'（启用）' if i['enabled'] else '（停用）'}：{i['description']}" for i in items) or "还没有技能"
        return ok(text, {"items": items, "ui": _ui("/skills", "skills", "技能")})
    if what == "workflows":
        async with SessionLocal() as db:
            rows = (await db.execute(select(Workflow).order_by(Workflow.id))).scalars().all()
        items = [{"id": r.id, "name": r.name, "description": r.description, "steps": len(skills_core._loads(r.steps, []))} for r in rows]
        text = "\n".join(f"{i['name']}（{i['steps']} 步）：{i['description']}" for i in items) or "还没有工作流"
        return ok(text, {"items": items, "ui": _ui("/workflows", "workflows", "工作流")})
    if what == "documents":
        docs = await kb.list_documents()
        items = [{"id": d.get("id"), "name": d.get("name"), "chunks": d.get("chunk_count")} for d in docs]
        text = "\n".join(f"{i['name']}（{i.get('chunks')} 个片段）" for i in items) or "知识库还是空的"
        return ok(text, {"items": items, "ui": _ui("/knowledge", "kb-docs", "知识库")})
    if what == "tools":
        from app.tools.base import all_specs
        from app.db.kv import kv_get

        async with SessionLocal() as db:
            flags = await kv_get(db, "tool.enabled") or {}
        specs = [s for s in all_specs() if s.category != SETUP_CATEGORY]
        items = [{"name": s.name, "display_name": s.display_name, "enabled": bool(flags.get(s.name, s.default_enabled))} for s in specs]
        text = "\n".join(f"{i['display_name']} ({i['name']})：{'开' if i['enabled'] else '关'}" for i in items)
        return ok(text, {"items": items, "ui": _ui("/tools", "tools", "工具")})
    if what == "mcp":
        from app.core import mcp
        async with SessionLocal() as db:
            servers = await mcp.load_servers(db)
        items = [{"id": s["id"], "name": s["name"], "enabled": s.get("enabled"), "trusted": s.get("trusted")} for s in servers]
        text = "\n".join(f"{i['name']}：{'启用' if i['enabled'] else '停用'} / {'已信任' if i['trusted'] else '未信任'}" for i in items) or "还没有 MCP 服务器"
        return ok(text, {"items": items, "ui": _ui("/settings", "mcp", "设置 → MCP 服务器")})
    return fail("未知盘点对象，支持 models / skills / workflows / documents / tools / mcp", code="invalid_what")


# ---------------------------------------------------------------------------
# 3. 切换默认模型
# ---------------------------------------------------------------------------

def _match_models(rows: list[ModelConfig], query: str) -> list[ModelConfig]:
    q = query.strip().lower()
    if not q:
        return []
    exact = [r for r in rows if r.name.lower() == q or r.model.lower() == q or str(r.id) == q]
    if exact:
        return exact
    contains = [r for r in rows if q in r.name.lower() or q in r.model.lower()]
    if contains:
        return contains
    toks = [t for t in re.split(r"[\s_\-/]+", q) if len(t) >= 2]
    if toks:
        scored = [(sum(1 for t in toks if t in f"{r.name} {r.model}".lower()), r) for r in rows]
        hits = [r for score, r in scored if score == len(toks)]
        if hits:
            return hits
    return []


async def _switch_model(args: SwitchModelIn) -> str:
    if not args.query.strip():
        return fail("请告诉我要切换到哪个模型（例如「切换到 qwen3.5-plus」）", code="missing_arg")
    async with SessionLocal() as db:
        stmt = select(ModelConfig).order_by(ModelConfig.id)
        if args.kind in ("chat", "embedding", "vision"):
            stmt = stmt.where(ModelConfig.kind == args.kind)
        rows = list((await db.execute(stmt)).scalars().all())
        hits = _match_models(rows, args.query)
        if not hits:
            names = "、".join(f"{r.name}({r.model})" for r in rows[:8]) or "无"
            return fail(f"没找到匹配的模型。当前已有：{names}。可让我先列出所有模型", code="model_not_found")
        if len(hits) > 1:
            detail = "\n".join(f"- {r.id}. {r.name} · {r.model} [{r.kind}]" for r in hits[:8])
            return fail(f"匹配到多个模型，请说得更具体一点：\n{detail}", code="ambiguous_model")
        target = hits[0]
        if target.is_default:
            return ok(
                f"「{target.name}」已经是默认{target.kind}模型，无需切换。",
                {"id": target.id, "model": target.model, "ui": _ui("/settings", "models", "设置 → 模型供应商")},
            )
        if not target.api_key_enc:
            return fail(
                f"「{target.name}」还没有填 API Key，无法直接切换。请先到「设置 → 模型供应商」点「编辑」补齐 Key。",
                code="missing_key",
                data={"ui": _ui("/settings", "models", "设置 → 模型供应商")},
            )
        if not await _confirm(
            f"切换默认模型为 {target.name}",
            f"{target.model} · {target.base_url}（后续对话将使用这个模型）",
            "setup_switch_model",
            {"id": target.id, "name": target.name, "model": target.model, "kind": target.kind},
            risk="low",
        ):
            return fail("用户拒绝了切换", code="approval_denied")
        await db.execute(
            update(ModelConfig).where(ModelConfig.kind == target.kind).values(is_default=False)
        )
        target.is_default = True
        await db.commit()
        await db.refresh(target)
    return ok(
        f"已切换到「{target.name}」（{target.model}），后续对话默认用它。",
        {"id": target.id, "name": target.name, "model": target.model, "kind": target.kind,
         "ui": _ui("/settings", "models", "设置 → 模型供应商"), "refresh": "models"},
    )


# ---------------------------------------------------------------------------
# 4. 搭建 / 管理技能
# ---------------------------------------------------------------------------

async def _skill(args: SkillIn) -> str:
    act = args.action.strip().lower()
    ui = _ui("/skills", "skills", "技能")
    if act == "list":
        return await _list_items(ListIn(what="skills"))
    if not _no_secret(args.model_dump()):
        return fail("出于安全，不能通过对话传递 API Key 或写入明文 Key", code="key_in_chat_forbidden")

    async with SessionLocal() as db:
        if act == "create":
            payload = args.model_dump()
            if not payload["name"].strip():
                return fail("请告诉我技能叫什么名字（name）", code="missing_arg")
            if payload["kind"] == "prompt" and len(payload["prompt"].strip()) < 8:
                return fail("提示词技能需要至少 8 字的 prompt，写清这一步怎么做", code="missing_arg")
            if payload["kind"] == "code" and not payload["code"].strip():
                return fail("代码技能需要 code 内容，且定义 run(args) 函数", code="missing_arg")
            summary = f"名称：{payload['name']}；类型：{'提示词模板' if payload['kind'] == 'prompt' else 'Python 代码'}"
            if not await _confirm(f"搭建技能：{payload['name']}", summary, "setup_create_skill",
                                  {"name": payload["name"], "kind": payload["kind"], "description": payload["description"]}):
                return fail("用户拒绝了创建", code="approval_denied")
            try:
                row = await skills_core.create_skill_row(db, payload)
            except ValueError as exc:
                return fail(str(exc), code="invalid_skill")
            await db.commit()
            await skills_core.sync_skill_tools(db)
            return ok(
                f"技能「{row.name}」已创建并启用，可在「技能」页查看，也可在工作流步骤里直接引用。",
                {"id": row.id, "name": row.name, "slug": row.slug, "ui": ui, "refresh": "skills"},
            )

        if act in ("update", "toggle"):
            row = await db.get(Skill, args.skill_id)
            if row is None:
                return fail("找不到该技能，请先让我列出所有技能", code="not_found")
            if act == "toggle":
                if args.enabled is None:
                    return fail("请指定启用或停用（enabled）", code="missing_arg")
                if not await _confirm(f"{'启用' if args.enabled else '停用'}技能 {row.name}", f"技能 ID：{row.id}",
                                      "setup_toggle_skill", {"id": row.id, "enabled": args.enabled}):
                    return fail("用户拒绝了该变更", code="approval_denied")
                row.enabled = args.enabled
                await db.commit()
                await skills_core.sync_skill_tools(db)
                return ok(f"技能「{row.name}」已{'启用' if args.enabled else '停用'}",
                          {"id": row.id, "ui": ui, "refresh": "skills"})
            cleaned, errors = skills_core.clean_payload(args.model_dump(), allow_slug=row.slug)
            if errors:
                return fail("；".join(errors), code="invalid_skill")
            cleaned["slug"] = row.slug
            if not await _confirm(f"修改技能 {row.name}", f"将更新名称、描述与内容", "setup_update_skill",
                                  {"id": row.id, "name": cleaned["name"]}):
                return fail("用户拒绝了该变更", code="approval_denied")
            for k, v in cleaned.items():
                setattr(row, k, v)
            await db.commit()
            await skills_core.sync_skill_tools(db)
            return ok(f"技能「{row.name}」已更新", {"id": row.id, "ui": ui, "refresh": "skills"})

    return fail("未知操作，支持 create / list / update / toggle", code="invalid_action")


# ---------------------------------------------------------------------------
# 5. 搭建 / 管理工作流
# ---------------------------------------------------------------------------

async def _workflow(args: WorkflowIn2) -> str:
    act = args.action.strip().lower()
    ui = _ui("/workflows", "workflows", "工作流")
    if act == "list":
        return await _list_items(ListIn(what="workflows"))
    if not _no_secret(args.model_dump()):
        return fail("出于安全，不能通过对话传递 API Key 或写入明文 Key", code="key_in_chat_forbidden")

    from app.api.workflows import WorkflowIn as WfSchema, create_workflow as api_create, update_workflow as api_update

    body = WfSchema(
        name=args.name.strip(),
        description=args.description.strip(),
        params=args.params,
        steps=args.steps,
        tools=args.tools,
    )
    if act == "create":
        if not body.name:
            return fail("请告诉我工作流叫什么名字", code="missing_arg")
        if not body.steps:
            return fail("工作流至少需要一步（steps）", code="missing_arg")
        summary = f"名称：{body.name}；共 {len(body.steps)} 步"
        if not await _confirm(f"搭建工作流：{body.name}", summary, "setup_create_workflow",
                              {"name": body.name, "steps": body.steps, "params": body.params}):
            return fail("用户拒绝了创建", code="approval_denied")
        async with SessionLocal() as db:
            res = await api_create(body, db)
        return ok(
            f"工作流「{res['name']}」已创建（{len(res['steps'])} 步{'，参数：' + '、'.join(res['params']) if res['params'] else ''}），可在「工作流」页直接填参运行。",
            {"id": res["id"], "name": res["name"], "steps": res["steps"], "ui": ui, "refresh": "workflows"},
        )
    if act == "update":
        if not args.workflow_id:
            return fail("请提供要修改的工作流 ID", code="missing_arg")
        if not await _confirm(f"修改工作流 {args.name or args.workflow_id}", f"共 {len(body.steps)} 步",
                              "setup_update_workflow", {"id": args.workflow_id, "name": body.name}):
            return fail("用户拒绝了该变更", code="approval_denied")
        async with SessionLocal() as db:
            res = await api_update(args.workflow_id, body, db)
        return ok(f"工作流「{res['name']}」已更新", {"id": res["id"], "ui": ui, "refresh": "workflows"})
    return fail("未知操作，支持 create / list / update", code="invalid_action")


# ---------------------------------------------------------------------------
# 6. 搭建知识库
# ---------------------------------------------------------------------------

async def _kb_build(args: KbSetupIn) -> str:
    act = args.action.strip().lower()
    ui = _ui("/knowledge", "kb-upload", "知识库")
    if act == "status":
        docs = await kb.list_documents()
        st = await kb.embeddings_status()
        mode = "BM25 + 向量混合检索" if st.get("configured") else "纯 BM25 关键词检索"
        text = f"知识库共 {len(docs)} 份文档 / {st.get('total', 0)} 个片段，已向量化 {st.get('covered', 0)} 个；当前检索：{mode}"
        return ok(text, {"documents": len(docs), **st, "ui": _ui("/knowledge", "kb-docs", "知识库 → 文档列表")})
    if act == "search":
        if not args.query.strip():
            return fail("请提供检索关键词", code="missing_arg")
        hits = await kb.search(args.query.strip(), top_k=5)
        text = "\n".join(f"[{i+1}] {h.get('doc_name') or h.get('title') or ''}: {str(h.get('text', ''))[:180]}" for i, h in enumerate(hits))
        return ok(text or "没有命中片段", {"count": len(hits), "ui": _ui("/knowledge", "kb-search", "知识库 → 检索测试")})
    if act == "guide":
        return ok(
            "本地文件请拖进「知识库」页的上传区（支持 PDF / Word / Excel / Markdown / 文本）；"
            "如果文件已放在工作区授权目录内，也可以直接报相对路径让我导入。上传后可一键开启混合检索。",
            {"ui": ui},
        )
    if act == "import":
        if not args.path.strip():
            return fail("请告诉我要导入的文件路径（工作区相对路径或授权目录内的路径）", code="missing_arg")
        if not await _confirm("导入知识库文档", f"路径：{args.path}", "setup_kb_import", {"path": args.path}):
            return fail("用户拒绝了该操作", code="approval_denied")
        from app.core.extract import extract_document
        from app.core.workspace import WorkspaceError, load_roots, resolve_in_roots

        try:
            _, roots = await load_roots()
            target = resolve_in_roots(args.path, roots, must_exist=True)
        except WorkspaceError as exc:
            return fail(f"{exc}。若是本机其他位置的文件，请先在「设置 → 工作区与授权目录」授权，或拖进知识库上传区", code="path_denied")
        doc = extract_document(target, max_rows=200)
        res = await kb.index_document(args.name.strip() or target.name, doc["text"][:600_000],
                                      source=f"workspace:{args.path}", size=target.stat().st_size)
        return ok(f"已导入「{res['name']}」，切分为 {res['chunk_count']} 个片段。",
                  {**res, "ui": _ui("/knowledge", "kb-docs", "知识库 → 文档列表"), "refresh": "kb"})
    if act == "rebuild":
        async with SessionLocal() as db:
            st = await kb.embeddings_status()
            need_model = not st.get("configured")
            summary = f"为 {st.get('total', 0)} 个片段建立向量索引" + ("（将借用主模型 Key 自动创建向量模型）" if need_model else "")
            if not await _confirm("搭建知识库混合检索", summary, "setup_kb_rebuild",
                                  {"total": st.get("total", 0), "auto_model": need_model}):
                return fail("用户拒绝了该操作", code="approval_denied")
            if need_model:
                m = await setup_core.ensure_kind_model(db, "embedding")
                if not m.get("ok"):
                    return fail("自动创建向量模型失败：" + str(m.get("note")), code="model_test_failed", data=m)
                model_note = f"已自动创建向量模型 {m.get('model')}；"
            else:
                model_note = ""
        res = await kb.rebuild_embeddings()
        return ok(f"{model_note}向量索引完成：{res.get('embedded', 0)}/{res.get('total', 0)} 个片段，知识库已启用混合检索。",
                  {**res, "ui": _ui("/knowledge", "kb-docs", "知识库 → 文档列表"), "refresh": "kb"})
    return fail("未知操作，支持 status / import / rebuild / search / guide", code="invalid_action")


def register_app_tools() -> None:
    specs = [
        ToolSpec(
            name="setup_navigate",
            display_name="定位界面",
            description="带用户找到软件里的任意界面或区块并高亮（如「切换模型的界面」「技能在哪」「知识库」「MCP」）。用户问「在哪」「带我去」「帮我找到」时优先调用。只读，无需审批。",
            category=SETUP_CATEGORY,
            args_model=NavigateIn,
            handler=_navigate,
            default_enabled=True,
        ),
        ToolSpec(
            name="setup_list_items",
            display_name="盘点已有内容",
            description="列出软件里已有的模型（models）、技能（skills）、工作流（workflows）、知识库文档（documents）、工具开关（tools）或 MCP 服务器（mcp）。在切换/修改前先查清有哪些可选对象。",
            category=SETUP_CATEGORY,
            args_model=ListIn,
            handler=_list_items,
            default_enabled=True,
        ),
        ToolSpec(
            name="setup_switch_model",
            display_name="切换默认模型",
            description="把某个已有模型设为默认（按名称、模型 ID 或模型名模糊匹配），用于「帮我切换到 xxx 模型」。匹配不唯一时列出候选请用户确认；不会创建模型或接收 API Key。",
            category=SETUP_CATEGORY,
            args_model=SwitchModelIn,
            handler=_switch_model,
            default_enabled=True,
        ),
        ToolSpec(
            name="setup_skill",
            display_name="搭建与管理技能",
            description="创建提示词技能（prompt + 步骤模板）或代码技能（Python run(args)，保存后自动注册为 skill_<slug> 工具），也可列出/修改/启停技能。用户说「帮我搭一个技能」时，能写成可执行代码技能的优先写 code（真正会被 Agent 调用）；prompt 技能不会按聊天自动触发，需在工作流步骤引用或由 AI 构建工作流选用。",
            category=SETUP_CATEGORY,
            args_model=SkillIn,
            handler=_skill,
            default_enabled=True,
        ),
        ToolSpec(
            name="setup_workflow",
            display_name="搭建与管理工作流",
            description="创建步骤式工作流（name + steps，步骤里可用 {参数} 或 {参数=默认值}），也可列出/修改。用户说「帮我搭个工作流」时，根据目的写出 3-6 个具体可执行步骤后创建。",
            category=SETUP_CATEGORY,
            args_model=WorkflowIn2,
            handler=_workflow,
            default_enabled=True,
        ),
        ToolSpec(
            name="setup_kb_build",
            display_name="搭建知识库",
            description="查看知识库状态、导入授权工作区内的文档、一键开启 BM25+向量混合检索（rebuild，自动借用主模型 Key 建向量模型并重建索引）、检索测试或给出上传引导。",
            category=SETUP_CATEGORY,
            args_model=KbSetupIn,
            handler=_kb_build,
            default_enabled=True,
        ),
    ]
    from app.tools.base import get_spec

    for spec in specs:
        if get_spec(spec.name) is None:
            register(spec)
