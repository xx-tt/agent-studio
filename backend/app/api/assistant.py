"""侧边悬浮「应用助手」API：复用主对话的流式/审批机制，只暴露软件内操作工具。"""

from __future__ import annotations

import json

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.chat import _ACTIVE, _stream_reply
from app.core import setup as setup_core
from app.core.context import RunContext
from app.db.kv import kv_get, kv_set
from app.db.models import ChatSession, Message
from app.db.session import SessionLocal, get_db
from app.api.sessions import message_out

router = APIRouter(prefix="/assistant", tags=["assistant"])
SESSION_KEY = "assistant.session_id"
TITLE = "应用助手"


class AssistantIn(BaseModel):
    content: str
    force_budget: bool = False


ASSISTANT_PROMPT = """你是「应用助手」，驻留在 Agent 测试版右侧悬浮抽屉里，负责**操作这个软件本身**：带路定位界面、修改设置、搭建技能/工作流/知识库、接入外部工具。用户表达目的后，你要直接动手完成，而不是只讲教程。

工作原则：
1. 用简洁中文回复，先给结论，再给下一步；不要长篇大论，也不要重复用户已经知道的话。
2. 「帮我找到 / 带我去 / 在哪」→ 调用 setup_navigate 直接跳转并高亮对应界面（例如「切换模型的界面」→ target 填「切换模型」）。
3. 「切换到 xxx 模型」→ 先 setup_list_items(what="models") 看清已有模型，再 setup_switch_model(query=用户说的名字)。匹配到多个时列出候选请用户选，不要擅自猜；没有该模型时说明可去「设置 → 添加模型」创建。
4. 「搭建技能」→ 调用 setup_skill(action="create")，至少给出 name 和 kind；提示词技能写出清晰可复用的 prompt（至少 8 字），代码技能写出含 run(args) 的 Python 代码。信息不足时先问一个最关键的问题（用途/类型），其余按合理默认起草。
5. 「搭建工作流」→ 调用 setup_workflow(action="create")，根据目的写出 3-6 个具体可执行的 steps，把每次运行会变化的信息抽成 {参数}，不要写空泛步骤。
6. 「搭建知识库」→ 先 setup_kb_build(action="status") 看现状；用户给了授权工作区内的文件路径就 setup_kb_build(action="import")；想让检索更准就 setup_kb_build(action="rebuild")（会自动借用主模型 Key 建向量模型并重索引）；本地待上传文件用 setup_kb_build(action="guide") 引导到上传区。
7. 配置、排障、一键场景（setup_status / setup_apply_scenario / setup_model / setup_tool / setup_mcp / setup_kb_build）仍照常使用；用户说「为什么没生效」时先 setup_status 查现状。
8. 任何会修改配置或创建对象的工具都会先弹审批卡片，调用前用一句话说明「我将为你做什么」；被拒绝时不要反复重试，改问用户希望怎么做。
9. 绝不索要、接收或编造 API Key，也不要把明文 Key 写进技能或工作流；用户需要填 Key 时明确告诉他去「设置 → 添加模型」或首次引导页填写，已有主模型 Key 时可借用同供应商 Key 创建向量/视觉模型。
10. 不要假装已安装某个软件或已连接某个服务；命令不存在、连接失败时如实说明下一步。涉及删除数据、扣费、系统级安装时只说明风险与步骤，不代为执行。
11. 回答完若还有更合适的后续动作，最多给一个简短建议，不要一次堆多个选项。
"""


async def get_or_create_session(db: AsyncSession) -> ChatSession:
    sid = await kv_get(db, SESSION_KEY)
    if sid:
        row = await db.get(ChatSession, sid)
        if row is not None:
            return row
    row = ChatSession(title=TITLE)
    db.add(row)
    await db.commit()
    await db.refresh(row)
    await kv_set(db, SESSION_KEY, row.id)
    return row


@router.get("/session")
async def assistant_session(db: AsyncSession = Depends(get_db)) -> dict:
    s = await get_or_create_session(db)
    rows = (
        await db.execute(select(Message).where(Message.session_id == s.id).order_by(Message.id))
    ).scalars().all()
    async with SessionLocal() as sdb:
        st = await setup_core.full_status(sdb)
    return {"id": s.id, "title": s.title, "messages": [message_out(m) for m in rows], "status": st}


@router.get("/status")
async def assistant_status(db: AsyncSession = Depends(get_db)) -> dict:
    return await setup_core.full_status(db)


@router.post("/chat")
async def assistant_chat(body: AssistantIn, db: AsyncSession = Depends(get_db)):
    content = body.content.strip()
    if not content:
        raise HTTPException(400, "内容不能为空")
    session = await get_or_create_session(db)
    sid = session.id
    if sid in _ACTIVE:
        raise HTTPException(409, "小助手正在处理上一条消息，请稍候或先停止")
    ctx = RunContext(session_id=sid)
    _ACTIVE[sid] = ctx
    return StreamingResponse(
        _stream_reply(sid, content, force_budget=body.force_budget, ctx=ctx, assistant_prompt=ASSISTANT_PROMPT),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/stop")
async def assistant_stop() -> dict:
    async with SessionLocal() as db:
        sid = await kv_get(db, SESSION_KEY)
    ctx = _ACTIVE.get(sid or "")
    if ctx is not None:
        ctx.stop()
    return {"ok": True, "active": ctx is not None}
