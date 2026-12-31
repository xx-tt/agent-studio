"""知识库检索工具：kb_search。"""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.core import kb
from app.core.context import current_ctx
from app.core.workspace import audit
from app.tools.base import ToolSpec, register
from app.tools.result import ok


class KbSearchArgs(BaseModel):
    query: str = Field(min_length=1, description="检索关键词或问题（中文/英文）")
    top_k: int = Field(default=5, ge=1, le=10, description="返回片段数，1-10，默认 5")


async def kb_search_run(args: KbSearchArgs) -> str:
    ctx = current_ctx()
    session_id = ctx.session_id if ctx else ""
    if await kb.count_documents() == 0:
        return ok("知识库里还没有文档，请让用户到「知识库」页面上传或从工作区添加文档", {"results": [], "count": 0})
    res = await kb.search_hybrid(args.query, args.top_k)
    hits = res["hits"]
    retrieval = res.get("retrieval") or {}
    if not hits:
        return ok(
            f"知识库检索「{args.query}」：没有命中任何片段",
            {"results": [], "count": 0, "query": args.query, "retrieval": retrieval},
        )
    items = [
        {
            "n": i,
            "doc": h["doc_name"],
            "chunk": h["chunk"] + 1,
            "text": h["text"][:600],
            "score": h["score"],
        }
        for i, h in enumerate(hits, 1)
    ]
    lines = [f"[{it['n']}] 来源：{it['doc']}（第 {it['chunk']} 段）\n{it['text']}" for it in items]
    mode_label = "混合检索（关键词+向量）" if retrieval.get("mode") == "hybrid" else "关键词检索"
    summary = f"知识库{mode_label}「{args.query}」：命中 {len(items)} 条（" + "、".join(f"{it['doc']}#{it['chunk']}" for it in items[:4]) + "）"
    await audit(session_id, "kb_search", "search", args.query, summary=summary)
    return ok(
        summary + "。回答时必须用 [编号] 标注出处。",
        {
            "query": args.query,
            "count": len(items),
            "results": items,
            "content": "\n\n".join(lines),
            "retrieval": retrieval,
        },
    )


register(
    ToolSpec(
        name="kb_search",
        display_name="知识库检索",
        description=(
            "在用户本地知识库里检索与问题相关的原文片段（来自用户上传/添加的文档），返回带编号的来源和原文。"
            "回答与知识库内容相关的问题时使用，并在回答中用 [编号] 标注出处；知识库里没有就如实说明。"
        ),
        category="search",
        args_model=KbSearchArgs,
        handler=kb_search_run,
    )
)
