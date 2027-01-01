"""长期记忆与工作记忆工具。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from app.core import session_state
from app.core.context import current_ctx
from app.core.workspace import WorkspaceError, audit, load_roots, rel_display, resolve_in_roots
from app.tools.base import ToolSpec, register
from app.tools.result import fail, ok


class RememberArgs(BaseModel):
    content: str = Field(min_length=1, max_length=500, description="要长期记住的内容，一句话说清，例如「用户偏好中文回答，报告用简洁风格」")
    kind: Literal["preference", "fact", "note"] = Field(default="preference", description="preference=用户偏好/习惯；fact=稳定事实；note=其他备注")


async def remember_run(args: RememberArgs) -> str:
    ctx = current_ctx()
    session_id = ctx.session_id if ctx else ""
    text = " ".join(args.content.split()).strip()
    if not text:
        return fail("记忆内容为空")
    row = await session_state.remember(text, args.kind)
    await audit(session_id, "remember", "memory", f"#{row.id}", summary=text[:120])
    return ok(f"已保存到长期记忆（#{row.id}）：{text[:80]}", {"id": row.id, "kind": row.kind, "content": row.content})


class RecallArgs(BaseModel):
    query: str = Field(default="", description="关键词；留空则返回全部长期记忆")
    limit: int = Field(default=10, ge=1, le=50, description="最多返回多少条长期记忆，1-50，默认 10")


async def recall_run(args: RecallArgs) -> str:
    rows = await session_state.list_memories()
    q = args.query.strip().lower()
    if q:
        rows = [r for r in rows if q in r["content"].lower() or any(tok and tok in r["content"].lower() for tok in q.split())]
    rows = rows[-args.limit :]
    if not rows:
        return ok("没有找到匹配的长期记忆" if q else "还没有保存任何长期记忆", {"items": [], "count": 0})
    lines = [f"{r['id']}. [{r['kind']}] {r['content']}" for r in rows]
    return ok(f"找到 {len(rows)} 条长期记忆", {"items": rows, "count": len(rows), "preview": "\n".join(lines)})


class TaskMemoryArgs(BaseModel):
    goal: str | None = Field(default=None, description="更新当前会话的任务目标（做复杂任务时设置一次即可）")
    note: str | None = Field(default=None, description="往工作记忆里追加一条备注/结论，跨轮保留")
    artifact: str | None = Field(default=None, description="登记一个中间产物或输出文件（相对工作区根目录）")


async def task_memory_run(args: TaskMemoryArgs) -> str:
    ctx = current_ctx()
    session_id = ctx.session_id if ctx else ""
    if not session_id:
        return fail("当前没有会话上下文")
    changed: list[str] = []
    if args.goal and args.goal.strip():
        await session_state.set_goal(session_id, args.goal.strip())
        changed.append("目标")
    if args.note and args.note.strip():
        await session_state.record_step(session_id, "note", args.note.strip())
        changed.append("备注")
    if args.artifact and args.artifact.strip():
        try:
            root, roots = await load_roots()
            target = resolve_in_roots(args.artifact, roots)
            rel = rel_display(target, root)
        except WorkspaceError as exc:
            return fail(str(exc), code="path_denied")
        await session_state.record_artifact(session_id, rel, "file", rel)
        changed.append("产物")
    mem = await session_state.get_memory(session_id)
    if not changed:
        return ok("工作记忆未变化（未提供 goal / note / artifact）", {"memory": mem})
    await audit(session_id, "task_memory", "memory", "session", summary=f"更新工作记忆：{'、'.join(changed)}")
    detail = "，".join(f"{c}" for c in changed)
    return ok(f"已更新会话工作记忆（{detail}）", {"memory": mem, "changed": changed})


register(
    ToolSpec(
        name="remember",
        display_name="记住偏好",
        description=(
            "把用户明确表达的长期偏好、习惯或稳定事实保存到长期记忆（之后每次对话都会带上）。"
            "例如用户说「以后回答都用中文」「我的项目都在 D:\\code」「报告尽量简洁」，或明确说「记住…」时调用。"
            "只保存跨会话仍然有用的信息；一次性内容不要存。"
        ),
        category="agent",
        args_model=RememberArgs,
        handler=remember_run,
    )
)

register(
    ToolSpec(
        name="recall",
        display_name="回忆",
        description=(
            "按关键词检索跨会话长期记忆（用户偏好、稳定事实、备注），query 留空则返回全部，limit 控制条数（1-50）。"
            "系统平时已自动把长期记忆放进上下文；只有在需要精确查找某条记录时才调用。"
            "无匹配时返回 ok=true 且 data.count=0，这不是错误。"
        ),
        category="agent",
        args_model=RecallArgs,
        handler=recall_run,
    )
)

register(
    ToolSpec(
        name="task_memory",
        display_name="工作记忆",
        description=(
            "维护当前会话的工作记忆：设置任务目标、追加关键结论备注、登记中间产物路径。"
            "系统会自动记录每次工具调用和生成的文件；只有需要显式补充目标或重要结论时调用。"
        ),
        category="agent",
        args_model=TaskMemoryArgs,
        handler=task_memory_run,
    )
)
