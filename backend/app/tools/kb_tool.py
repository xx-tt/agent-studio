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
    doc_filter: str = Field(default="", description="可选，按文档名子串过滤，只查某一份/某一类文档，如「工具手册」")


async def kb_search_run(args: KbSearchArgs) -> str:
    ctx = current_ctx()
    session_id = ctx.session_id if ctx else ""
    if await kb.count_documents() == 0:
        return ok("知识库里还没有文档，请让用户到「知识库」页面上传或从工作区添加文档", {"results": [], "count": 0})
    needle = args.doc_filter.strip().lower()
    # 指定文档过滤时先扩大候选，避免过滤后条数不足
    fetch_k = min(30, max(args.top_k * 3, 10)) if needle else args.top_k
    res = await kb.search_hybrid(args.query, fetch_k)
    hits = res["hits"]
    if needle:
        hits = [h for h in hits if needle in (h.get("doc_name") or "").lower()][: args.top_k]
    retrieval = res.get("retrieval") or {}
    if needle:
        retrieval["doc_filter"] = args.doc_filter.strip()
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
    scope = f"，限定文档含「{args.doc_filter.strip()}」" if needle else ""
    summary = f"知识库{mode_label}「{args.query}」{scope}：命中 {len(items)} 条（" + "、".join(f"{it['doc']}#{it['chunk']}" for it in items[:4]) + "）"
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
            "在用户本地知识库里检索与问题相关的原文片段（来自用户上传/添加的文档），返回带编号的来源、原文、"
            "检索模式（BM25 关键词或 BM25+向量混合）与降级说明。top_k 1-10 默认 5；"
            "可用 doc_filter 按文档名子串过滤，只查某一篇文档。回答与知识库相关的问题时用 [编号] 标注出处；"
            "没有命中就如实说「知识库中没有找到」，不要编造。会话中系统已自动预检索高度相关的片段，不够时再换关键词调用本工具。"
        ),
        category="search",
        args_model=KbSearchArgs,
        handler=kb_search_run,
    )
)
