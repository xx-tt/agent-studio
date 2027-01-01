"""新手引导 / 场景一键配置 / 常用 MCP 模板。

原则：所有动作都基于已有配置 API 与 KV，幂等执行；不编造 API Key，
不静默安装系统依赖，失败时把原因和下一步明确返回给界面或配置助手。
"""

from __future__ import annotations

import shutil
from typing import Any

from sqlalchemy import asc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import kb, mcp
from app.core.embeddings import embed_texts
from app.core.security import decrypt_secret, encrypt_secret
from app.core.workspace import get_shell_config, save_shell_config
from app.db.kv import kv_get, kv_set
from app.db.models import ModelConfig

TOOL_PREFIX = "tool.enabled."

# 与前端 SettingsView.vue 的国内主流预设保持一致；按 base_url 匹配供应商
KIND_PRESETS: dict[str, list[dict[str, str]]] = {
    "chat": [
        {"label": "DeepSeek", "base_url": "https://api.deepseek.com/v1", "model": "deepseek-v4-flash"},
        {"label": "DeepSeek V4 Pro", "base_url": "https://api.deepseek.com/v1", "model": "deepseek-v4-pro"},
        {"label": "通义千问", "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1", "model": "qwen3.5-plus"},
        {"label": "智谱 GLM", "base_url": "https://open.bigmodel.cn/api/paas/v4", "model": "glm-5.1"},
        {"label": "Kimi", "base_url": "https://api.moonshot.cn/v1", "model": "kimi-k2.6"},
        {"label": "豆包·火山方舟", "base_url": "https://ark.cn-beijing.volces.com/api/v3", "model": "doubao-seed-2-2-turbo-261215"},
        {"label": "腾讯混元", "base_url": "https://api.hunyuan.cloud.tencent.com/v1", "model": "hunyuan-turbos-latest"},
        {"label": "腾讯 TokenHub", "base_url": "https://tokenhub.tencentmaas.com/v1", "model": "hy3-preview"},
        {"label": "百度千帆", "base_url": "https://qianfan.baidubce.com/v2", "model": "ernie-5.5-flash-preview"},
        {"label": "MiniMax", "base_url": "https://api.minimaxi.com/v1", "model": "MiniMax-M2.7"},
        {"label": "阶跃星辰", "base_url": "https://api.stepfun.com/v1", "model": "step-5"},
        {"label": "硅基流动", "base_url": "https://api.siliconflow.cn/v1", "model": "deepseek-ai/DeepSeek-V3"},
        {"label": "OpenAI", "base_url": "https://api.openai.com/v1", "model": "gpt-4o-mini"},
    ],
    "embedding": [
        {"label": "通义 text-embedding-v4", "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1", "model": "text-embedding-v4"},
        {"label": "智谱 embedding-3", "base_url": "https://open.bigmodel.cn/api/paas/v4", "model": "embedding-3"},
        {"label": "硅基流动 BAAI/bge-m3", "base_url": "https://api.siliconflow.cn/v1", "model": "BAAI/bge-m3"},
        {"label": "混元 hunyuan-embedding", "base_url": "https://api.hunyuan.cloud.tencent.com/v1", "model": "hunyuan-embedding"},
        {"label": "DeepSeek（无向量模型，需换供应商）", "base_url": "https://api.deepseek.com/v1", "model": ""},
    ],
    "vision": [
        {"label": "通义 qwen4-max（视觉/多模态）", "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1", "model": "qwen4-max"},
        {"label": "通义视觉 qwen-vl-max", "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1", "model": "qwen-vl-max"},
        {"label": "智谱 glm-4v-plus", "base_url": "https://open.bigmodel.cn/api/paas/v4", "model": "glm-4v-plus"},
        {"label": "混元 hunyuan-vision", "base_url": "https://api.hunyuan.cloud.tencent.com/v1", "model": "hunyuan-vision-latest"},
        {"label": "阶跃 step-3.7-flash", "base_url": "https://api.stepfun.com/v1", "model": "step-3.7-flash"},
        {"label": "硅基流动 Qwen2.5-VL", "base_url": "https://api.siliconflow.cn/v1", "model": "Qwen/Qwen2.5-VL-72B-Instruct"},
    ],
}

MCP_TEMPLATES: list[dict[str, Any]] = [
    {
        "key": "filesystem",
        "name": "文件系统",
        "desc": "让 Agent 按标准 MCP 协议读写你指定的目录（需本机有 Node.js / npx）",
        "command": "npx",
        "args": ["-y", "@modelcontextprotocol/server-filesystem", "{dir}"],
        "placeholder": "D:/my-project",
        "needs": ["dir"],
    },
    {
        "key": "fetch",
        "name": "网页抓取",
        "desc": "抓取并解析网页正文（需本机有 uvx / Python）",
        "command": "uvx",
        "args": ["mcp-server-fetch"],
        "placeholder": "",
        "needs": [],
    },
    {
        "key": "git",
        "name": "Git 仓库",
        "desc": "查询提交历史、分支与文件内容（需本机有 uvx）",
        "command": "uvx",
        "args": ["mcp-server-git", "--repository", "{dir}"],
        "placeholder": "D:/my-project",
        "needs": ["dir"],
    },
    {
        "key": "sqlite",
        "name": "SQLite 数据库",
        "desc": "只读/查询本地 SQLite 数据库（需本机有 uvx）",
        "command": "uvx",
        "args": ["mcp-server-sqlite", "--db-path", "{db}"],
        "placeholder": "D:/data/app.db",
        "needs": ["db"],
    },
    {
        "key": "sequential_thinking",
        "name": "分步推理",
        "desc": "给模型提供结构化逐步思考工具（需本机有 Node.js / npx）",
        "command": "npx",
        "args": ["-y", "@modelcontextprotocol/server-sequential-thinking"],
        "placeholder": "",
        "needs": [],
    },
]

SCENARIO_META: list[dict[str, Any]] = [
    {
        "key": "document_qa",
        "title": "文档问答更准确",
        "desc": "配好向量模型、重建索引，让知识库从关键词检索升级为语义混合检索",
        "icon": "knowledge",
    },
    {
        "key": "desktop",
        "title": "看懂并操作桌面",
        "desc": "配好视觉模型并开启桌面截屏、元素树、鼠标键盘和窗口工具",
        "icon": "desktop",
    },
    {
        "key": "dev",
        "title": "跑命令与写代码",
        "desc": "一键开启命令执行与 Python 执行，含常用安全命令白名单",
        "icon": "terminal",
    },
    {
        "key": "mcp",
        "title": "接入外部工具（MCP）",
        "desc": "从常用模板填好命令与参数，自动连接、启用并同步工具",
        "icon": "tools",
    },
]

DESKTOP_TOOLS = ["desktop_screenshot", "desktop_ui_tree", "desktop_input", "desktop_window"]


async def list_models(db: AsyncSession) -> list[ModelConfig]:
    return (
        await db.execute(select(ModelConfig).order_by(asc(ModelConfig.id)))
    ).scalars().all()


async def default_model(db: AsyncSession, kind: str = "chat") -> ModelConfig | None:
    rows = await list_models(db)
    for r in rows:
        if r.kind == kind and r.is_default:
            return r
    for r in rows:
        if r.kind == kind:
            return r
    return None


async def tool_enabled(db: AsyncSession, name: str) -> bool:
    raw = await kv_get(db, TOOL_PREFIX + name)
    return raw == "1" if raw is not None else False


async def set_tool_enabled(db: AsyncSession, name: str, enabled: bool) -> None:
    await kv_set(db, TOOL_PREFIX + name, "1" if enabled else "0")


async def status(db: AsyncSession) -> dict[str, Any]:
    rows = await list_models(db)
    chat = next((r for r in rows if r.kind == "chat" and r.is_default), None) or next((r for r in rows if r.kind == "chat"), None)
    emb = next((r for r in rows if r.kind == "embedding" and r.is_default), None) or next((r for r in rows if r.kind == "embedding"), None)
    vis = next((r for r in rows if r.kind == "vision" and r.is_default), None) or next((r for r in rows if r.kind == "vision"), None)
    shell = await get_shell_config(db)
    servers = await mcp.load_servers(db)
    docs = await kb.list_documents()
    emb_stat = await kb.embeddings_status()

    def brief(r: ModelConfig | None) -> dict[str, Any] | None:
        if r is None:
            return None
        return {
            "id": r.id,
            "name": r.name,
            "model": r.model,
            "base_url": r.base_url,
            "kind": r.kind,
            "has_key": bool(r.api_key_enc),
        }

    return {
        "onboarding_done": bool(chat and chat.api_key_enc),
        "chat": brief(chat),
        "embedding": brief(emb),
        "vision": brief(vis),
        "kb_docs": len(docs),
        "kb_chunks": emb_stat.get("total", 0),
        "kb_covered": emb_stat.get("covered", 0),
        "shell_enabled": bool(shell["enabled"]),
        "shell_tool_enabled": await tool_enabled(db, "shell_exec"),
        "desktop_enabled": {n: await tool_enabled(db, n) for n in DESKTOP_TOOLS},
        "kb_tool_enabled": await tool_enabled(db, "kb_search"),
        "mcp_count": len(servers),
        "mcp_connected": sum(1 for s in servers if mcp.connection_status(s["id"]) == "connected"),
        "scenarios": [scenario_status(s) for s in SCENARIO_META],
    }


def scenario_status(meta: dict[str, Any]) -> dict[str, Any]:
    """由外层 status 注入 ready 字段，这里仅留元信息。"""
    return {**meta, "ready": False, "hint": ""}


def _scenario_readiness(st: dict[str, Any], key: str) -> tuple[bool, str]:
    if key == "document_qa":
        if not st["embedding"]:
            return False, "还缺一个向量模型；已配置主模型时可一键借用同供应商 Key 自动创建"
        if st["kb_docs"] == 0:
            return False, "向量模型已就绪，去「知识库」上传一份文档即可开始问答"
        if st["kb_covered"] < st["kb_chunks"]:
            return False, f"还有 {st['kb_chunks'] - st['kb_covered']} 个片段没有向量索引，点一下即可补齐"
        return True, "混合检索已就绪"
    if key == "desktop":
        if not st["vision"]:
            return False, "还缺一个视觉模型；有同供应商 Key 时可一键自动创建"
        if not all(st["desktop_enabled"].values()):
            return False, "桌面工具尚未全部开启，点一下即可补齐"
        return True, "桌面操作已就绪"
    if key == "dev":
        if not (st["shell_enabled"] and st["shell_tool_enabled"]):
            return False, "开启命令执行与 Python 执行后即可让 Agent 写代码、跑脚本"
        return True, "命令与 Python 执行已就绪"
    if key == "mcp":
        if st["mcp_count"] == 0:
            return False, "选一个常用模板，自动填好命令并连接"
        if st["mcp_connected"] < st["mcp_count"]:
            return False, "有 MCP 服务器尚未连接，点「连接 / 测试」即可"
        return True, f"{st['mcp_count']} 个 MCP 服务器已就绪"
    return False, ""


def _inject_readiness(st: dict[str, Any]) -> dict[str, Any]:
    for s in st["scenarios"]:
        ready, hint = _scenario_readiness(st, s["key"])
        s["ready"] = ready
        s["hint"] = hint
    return st


async def full_status(db: AsyncSession) -> dict[str, Any]:
    return _inject_readiness(await status(db))


async def test_model(kind: str, base_url: str, api_key: str, model: str) -> tuple[bool, str]:
    """轻量连通性测试：chat/vision 发一句 ping；embedding 请求一次向量。"""
    if not model or not base_url:
        return False, "缺少模型名或 Base URL"
    try:
        if kind == "embedding":
            from langchain_openai import OpenAIEmbeddings

            client = OpenAIEmbeddings(model=model, base_url=base_url, api_key=api_key or "not-needed", timeout=20, max_retries=0)
            await __import__("asyncio").to_thread(client.embed_documents, ["ping"])
            return True, "向量接口连通"
        from langchain_core.messages import HumanMessage
        from app.llm.gateway import ChatTarget, build_chat_model

        target = ChatTarget(base_url=base_url, api_key=api_key, model=model)
        m = build_chat_model(target, temperature=0)
        res = await m.ainvoke([HumanMessage(content="ping，回复 pong 即可")])
        return True, str(getattr(res, "content", ""))[:80] or "接口连通"
    except Exception as exc:  # noqa: BLE001
        return False, f"{type(exc).__name__}: {str(exc)[:180]}"


async def ensure_kind_model(
    db: AsyncSession,
    kind: str,
    *,
    api_key: str = "",
    preset_model: str = "",
    preset_base_url: str = "",
    test: bool = True,
) -> dict[str, Any]:
    """确保某类模型存在：已有则复用；否则从同供应商预设借用主模型 Key 自动创建。"""
    existing = await default_model(db, kind)
    if existing is not None:
        key = decrypt_secret(existing.api_key_enc) if existing.api_key_enc else ""
        ok, note = await test_model(kind, existing.base_url, key, existing.model) if test else (True, "沿用已有配置")
        return {"created": False, "id": existing.id, "name": existing.name, "model": existing.model, "ok": ok, "note": note}

    chat = await default_model(db, "chat")
    chat_key = decrypt_secret(chat.api_key_enc) if chat and chat.api_key_enc else ""
    key = api_key.strip() or chat_key
    if not key:
        return {"created": False, "ok": False, "note": "尚未填写主模型 API Key，请先完成第 1 步配置"}

    presets = KIND_PRESETS.get(kind, [])
    picked = None
    if preset_model and preset_base_url:
        picked = {"label": preset_model, "base_url": preset_base_url, "model": preset_model}
    elif chat:
        for p in presets:
            if p["base_url"].rstrip("/") == chat.base_url.rstrip("/") and p["model"]:
                picked = p
                break
    if picked is None:
        picked = next((p for p in presets if p["model"]), None)
    if picked is None or not picked["model"]:
        return {"created": False, "ok": False, "note": "主模型供应商没有可用的同类预设，请在「设置 → 添加模型」里手动选一个"}

    ok, note = await test_model(kind, picked["base_url"], key, picked["model"]) if test else (True, "已保存，未做连通性测试")
    if not ok:
        return {"created": False, "ok": False, "note": f"自动创建 {picked['label']} 后测试未通过：{note}；可换一个预设或检查 Key"}

    cfg = ModelConfig(
        name=picked["label"],
        base_url=picked["base_url"],
        api_key_enc=encrypt_secret(key),
        model=picked["model"],
        kind=kind,
        is_default=True,
    )
    db.add(cfg)
    await db.commit()
    await db.refresh(cfg)
    return {"created": True, "id": cfg.id, "name": cfg.name, "model": cfg.model, "ok": True, "note": note + "（已借用主模型 Key 自动创建）"}


async def apply_scenario(db: AsyncSession, key: str, options: dict[str, Any] | None = None) -> dict[str, Any]:
    """幂等执行一个场景。返回执行动作、提示与是否仍缺用户输入。"""
    opts = options or {}
    actions: list[str] = []
    warnings: list[str] = []
    needs_input: dict[str, Any] | None = None
    st = await full_status(db)

    if key == "document_qa":
        res = await ensure_kind_model(
            db, "embedding",
            api_key=str(opts.get("api_key") or ""),
            preset_model=str(opts.get("model") or ""),
            preset_base_url=str(opts.get("base_url") or ""),
        )
        if res["ok"]:
            actions.append(("自动创建并启用向量模型：" + res["model"]) if res["created"] else ("向量模型已就绪：" + res["model"]))
        else:
            warnings.append(res["note"])
            needs_input = {"type": "embedding_model", "presets": KIND_PRESETS["embedding"]}
        await set_tool_enabled(db, "kb_search", True)
        actions.append("已开启知识库检索工具")
        docs = await kb.count_documents()
        if docs > 0:
            rebuilt = await kb.rebuild_embeddings()
            actions.append(f"已重建向量索引：{rebuilt.get('embedded', 0)}/{rebuilt.get('total', 0)} 个片段")
            if rebuilt.get("embedded", 0) == 0 and not needs_input:
                warnings.append("向量索引未生成，知识库会自动退化为关键词检索")
        else:
            warnings.append("知识库还没有文档，上传文件后会自动建向量索引")

    elif key == "desktop":
        res = await ensure_kind_model(
            db, "vision",
            api_key=str(opts.get("api_key") or ""),
            preset_model=str(opts.get("model") or ""),
            preset_base_url=str(opts.get("base_url") or ""),
            test=False,  # 视觉模型未必接受纯文本 ping，配置后由实际截屏验证
        )
        if res["ok"]:
            actions.append(("自动创建视觉模型：" + res["model"]) if res["created"] else ("视觉模型已就绪：" + res["model"]))
        else:
            warnings.append(res["note"])
            needs_input = {"type": "vision_model", "presets": KIND_PRESETS["vision"]}
        for name in DESKTOP_TOOLS:
            if not st["desktop_enabled"].get(name):
                await set_tool_enabled(db, name, True)
        actions.append("已开启桌面截屏、元素树、鼠标键盘与窗口工具")
        warnings.append("桌面输入类动作每次都会弹确认卡片，可随时在「工具」页关掉")

    elif key == "dev":
        shell_cfg = await save_shell_config(True, ["git", "python", "python3", "npm", "node"])
        await set_tool_enabled(db, "shell_exec", True)
        await set_tool_enabled(db, "python_exec", True)
        actions.append(f"已开启命令执行与 Python 执行（白名单：{', '.join(shell_cfg['allowlist'])}）")
        warnings.append("每条命令执行前仍会弹确认卡片，危险命令直接拒绝")

    elif key == "mcp":
        tpl_key = str(opts.get("template") or "filesystem")
        tpl = next((t for t in MCP_TEMPLATES if t["key"] == tpl_key), None)
        if tpl is None:
            warnings.append("未知的 MCP 模板")
            needs_input = {"type": "mcp_template", "templates": MCP_TEMPLATES}
        else:
            args = list(tpl["args"])
            replacements = {}
            for need in tpl["needs"]:
                val = str(opts.get(need) or opts.get("path") or "").strip()
                if not val:
                    warnings.append(f"缺少参数 {need}，请填好后再接入")
                    needs_input = {"type": "mcp_args", "template": tpl}
                    break
                replacements[need] = val
            if needs_input is None:
                args = [a.format(**replacements) if "{" in a else a for a in args]
                missing = shutil.which(tpl["command"])
                if not missing:
                    warnings.append(f"本机未检测到 {tpl['command']}，连接会失败；安装后点「连接 / 测试」即可")
                servers = await mcp.load_servers(db)
                exists = next((s for s in servers if s["command"] == tpl["command"] and s["args"] == args), None)
                if exists is None:
                    cfg = await mcp.create_server(db, {
                        "name": tpl["name"],
                        "command": tpl["command"],
                        "args": args,
                        "enabled": True,
                        "trusted": True,
                    })
                    actions.append(f"已创建 MCP 服务器「{tpl['name']}」并标记信任")
                else:
                    cfg = exists
                    actions.append(f"MCP 服务器「{tpl['name']}」已存在，直接测试连接")
                try:
                    res = await mcp.test_server(db, cfg)
                    if res.get("ok"):
                        await mcp.sync_mcp_tools(db)
                        actions.append(f"连接成功，同步了 {res.get('tool_count', 0)} 个工具")
                    else:
                        warnings.append("连接测试未通过：" + str(res.get("error") or res.get("message") or "未知错误"))
                except Exception as exc:  # noqa: BLE001
                    warnings.append(f"连接测试失败：{str(exc)[:200]}")
    else:
        return {"ok": False, "actions": [], "warnings": [f"未知场景：{key}"], "needs_input": None}

    final = await full_status(db)
    # 提示类 warnings（如「每次仍会弹确认卡片」）不算失败；只有阻塞性错误才算
    blocking = [w for w in warnings if any(k in w for k in ("未通过", "失败", "缺少", "还缺", "未检测到", "未生成", "未知", "尚未填写"))]
    return {
        "ok": not needs_input and not blocking,
        "actions": actions,
        "warnings": warnings,
        "needs_input": needs_input,
        "status": final,
    }
