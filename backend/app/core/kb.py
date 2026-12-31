"""本地知识库：文档切分 + BM25 检索（纯本地、无外部服务、零额外模型）。"""

from __future__ import annotations

import math
import re
from collections import Counter
from typing import Any

from sqlalchemy import delete, select

from app.db.models import KbChunk, KbDoc
from app.db.session import SessionLocal

CHUNK_SIZE = 520
CHUNK_OVERLAP = 70
_CJK = re.compile(r"[\u4e00-\u9fff]+")
_WORD = re.compile(r"[a-zA-Z0-9_]+")

# 分词缓存：chunk 内容不会变，按 chunk id 缓存「原文 + 词表」，避免每次检索都对全库重新分词。
# 进程内缓存，有上限；写入/删除文档时整体清空，保证不会读到旧内容。
_TOKEN_CACHE: dict[int, tuple[str, list[str]]] = {}
_TOKEN_CACHE_MAX = 20_000


def tokenize(text: str) -> list[str]:
    """英文/数字按词切，中文按二元组切（单字单独成词）。"""
    text = (text or "").lower()
    tokens: list[str] = []
    for m in _WORD.finditer(text):
        tokens.append(m.group(0))
    for m in _CJK.finditer(text):
        seg = m.group(0)
        if len(seg) == 1:
            tokens.append(seg)
        else:
            tokens.extend(seg[i : i + 2] for i in range(len(seg) - 1))
    return tokens


def split_chunks(text: str, size: int = CHUNK_SIZE, overlap: int = CHUNK_OVERLAP) -> list[str]:
    text = re.sub(r"\r\n?", "\n", text or "")
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    units: list[str] = []
    for p in paragraphs:
        if len(p) <= size:
            units.append(p)
        else:
            # 长段落：优先按句子/换行切，再硬切
            pieces = [x.strip() for x in re.split(r"(?<=[。！？!?；;.\n])", p) if x.strip()]
            buf = ""
            for piece in pieces:
                while len(piece) > size:
                    if buf:
                        units.append(buf)
                        buf = ""
                    units.append(piece[:size])
                    piece = piece[size - overlap :]
                if len(buf) + len(piece) <= size:
                    buf = (buf + piece) if buf else piece
                else:
                    if buf:
                        units.append(buf)
                    buf = piece
            if buf:
                units.append(buf)

    chunks: list[str] = []
    cur = ""
    for u in units:
        if not cur:
            cur = u
        elif len(cur) + 2 + len(u) <= size:
            cur = cur + "\n\n" + u
        else:
            chunks.append(cur)
            tail = cur[-overlap:] if overlap > 0 and len(cur) > overlap else ""
            cur = (tail + "\n\n" + u) if tail and len(tail) + 2 + len(u) <= size else u
    if cur:
        chunks.append(cur)
    return [c.strip() for c in chunks if c.strip()] or ([text.strip()] if text.strip() else [])


def _cached_tokens(chunk_id: int, text: str) -> list[str]:
    hit = _TOKEN_CACHE.get(chunk_id)
    if hit is not None and hit[0] == text:
        return hit[1]
    toks = tokenize(text)
    if len(_TOKEN_CACHE) >= _TOKEN_CACHE_MAX:
        _TOKEN_CACHE.clear()
    _TOKEN_CACHE[chunk_id] = (text, toks)
    return toks


async def index_document(name: str, text: str, *, source: str = "", size: int = 0) -> dict[str, Any]:
    chunks = split_chunks(text)
    if not chunks:
        raise ValueError("文档没有可索引的文字内容")
    _TOKEN_CACHE.clear()
    async with SessionLocal() as db:
        doc = KbDoc(name=name[:255], source=source[:1000], size=size, chunk_count=len(chunks))
        db.add(doc)
        await db.flush()
        for i, c in enumerate(chunks):
            db.add(KbChunk(doc_id=doc.id, idx=i, text=c))
        await db.commit()
        await db.refresh(doc)
        return doc_out(doc)


def doc_out(doc: KbDoc) -> dict[str, Any]:
    return {
        "id": doc.id,
        "name": doc.name,
        "source": doc.source,
        "size": doc.size,
        "chunk_count": doc.chunk_count,
        "created_at": doc.created_at.isoformat() if doc.created_at else None,
    }


async def list_documents() -> list[dict[str, Any]]:
    async with SessionLocal() as db:
        rows = (await db.execute(select(KbDoc).order_by(KbDoc.created_at.desc()))).scalars().all()
        return [doc_out(d) for d in rows]


async def delete_document(doc_id: str) -> bool:
    async with SessionLocal() as db:
        doc = await db.get(KbDoc, doc_id)
        if doc is None:
            return False
        await db.execute(delete(KbChunk).where(KbChunk.doc_id == doc_id))
        await db.delete(doc)
        await db.commit()
        _TOKEN_CACHE.clear()
        return True


async def count_documents() -> int:
    async with SessionLocal() as db:
        rows = (await db.execute(select(KbDoc.id))).scalars().all()
        return len(rows)


async def search(query: str, top_k: int = 5) -> list[dict[str, Any]]:
    q_tokens = tokenize(query)
    if not q_tokens:
        return []
    async with SessionLocal() as db:
        docs = {d.id: d for d in (await db.execute(select(KbDoc))).scalars().all()}
        chunks = (await db.execute(select(KbChunk).order_by(KbChunk.doc_id, KbChunk.idx))).scalars().all()
    if not chunks:
        return []
    tokenized: list[tuple[KbChunk, list[str]]] = []
    df: Counter[str] = Counter()
    for c in chunks:
        toks = _cached_tokens(c.id, c.text)
        if not toks:
            continue
        tokenized.append((c, toks))
        for t in set(toks):
            df[t] += 1
    n = len(tokenized)
    if n == 0:
        return []
    avgdl = sum(len(t) for _, t in tokenized) / n or 1.0
    k1, b = 1.5, 0.75
    qset = set(q_tokens)
    scored: list[tuple[float, KbChunk]] = []
    for c, toks in tokenized:
        tf = Counter(toks)
        dl = len(toks)
        score = 0.0
        for t in qset:
            f = tf.get(t, 0)
            if not f:
                continue
            idf = math.log(1 + (n - df[t] + 0.5) / (df[t] + 0.5))
            score += idf * (f * (k1 + 1)) / (f + k1 * (1 - b + b * dl / avgdl))
        if score > 0:
            scored.append((score, c))
    scored.sort(key=lambda x: -x[0])
    out: list[dict[str, Any]] = []
    for score, c in scored[:top_k]:
        doc = docs.get(c.doc_id)
        out.append(
            {
                "doc_id": c.doc_id,
                "doc_name": doc.name if doc else "未知文档",
                "chunk": c.idx,
                "text": c.text,
                "score": round(score, 3),
            }
        )
    return out


def format_context(hits: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]]]:
    """把检索片段整理成注入给模型的上下文与给前端展示的来源列表。"""
    lines = [
        "【知识库检索结果】下面是从用户本地知识库检索到的片段。回答与这些内容相关时，必须依据片段作答，"
        "并用 [编号] 在句末标注引用；片段没有覆盖的内容要直说「知识库中没有找到」，不要编造。"
    ]
    sources: list[dict[str, Any]] = []
    for i, h in enumerate(hits, 1):
        lines.append(f"[{i}] 来源：{h['doc_name']}（第 {h['chunk'] + 1} 段）\n{h['text']}")
        sources.append(
            {
                "n": i,
                "doc": h["doc_name"],
                "chunk": h["chunk"] + 1,
                "text": h["text"][:220],
                "score": h.get("score", 0),
            }
        )
    return "\n\n".join(lines), sources
