"""本地知识库：文档切分 + 混合检索（BM25 关键词 + 向量语义，RRF 排名融合）。

- 切分与 BM25 完全本地、零外部依赖；向量部分复用「设置」里的 OpenAI 兼容 embedding 模型（kind=embedding）。
- 未配置 embedding 模型时自动退化为纯 BM25；检索时 embedding 调用失败也降级 BM25 并在结果里标注。
- 向量以 float32 字节存 SQLite（KbChunk.embedding），本地规模（万级 chunk）下暴力余弦足够快。
"""

from __future__ import annotations

import math
import re
from collections import Counter
from typing import Any

import numpy as np
from sqlalchemy import delete, func, select

from app.db.models import KbChunk, KbDoc
from app.db.session import SessionLocal

CHUNK_SIZE = 520
CHUNK_OVERLAP = 70
RRF_K = 60  # RRF 常数：排名越靠前贡献越大，60 为论文推荐值
CANDIDATES = 30  # 每路检索进入融合的候选数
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
        rows = [KbChunk(doc_id=doc.id, idx=i, text=c) for i, c in enumerate(chunks)]
        db.add_all(rows)
        await db.flush()
        # 有 embedding 配置就顺手向量化（失败不影响入库，退化为纯 BM25，可后续重建补齐）
        vecs, _meta = await _try_embed([r.text for r in rows])
        if vecs is not None:
            for row, v in zip(rows, vecs):
                row.embedding = _vec_to_bytes(v)
        await db.commit()
        await db.refresh(doc)
        return doc_out(doc)


# ---------------------------------------------------------------------------
# 向量存取与余弦检索
# ---------------------------------------------------------------------------


def _vec_to_bytes(vec: list[float]) -> bytes:
    return np.asarray(vec, dtype=np.float32).tobytes()


def _bytes_to_vec(raw: bytes | None) -> np.ndarray | None:
    if not raw:
        return None
    try:
        return np.frombuffer(raw, dtype=np.float32)
    except Exception:  # noqa: BLE001
        return None


async def _try_embed(texts: list[str]) -> tuple[list[list[float]] | None, dict[str, Any]]:
    from app.core.embeddings import embed_texts

    return await embed_texts(texts)


def _cosine_ranked(qvec: list[float], pairs: list[tuple[Any, np.ndarray]], k: int) -> list[Any]:
    """按余弦相似度排序取前 k 个 chunk；维度不匹配（换过模型）的跳过。"""
    q = np.asarray(qvec, dtype=np.float32)
    nq = float(np.linalg.norm(q))
    if nq == 0:
        return []
    q = q / nq
    scored: list[tuple[float, Any]] = []
    for c, arr in pairs:
        nv = float(np.linalg.norm(arr))
        if nv == 0 or arr.shape[0] != q.shape[0]:
            continue
        scored.append((float(np.dot(q, arr) / nv), c))
    scored.sort(key=lambda x: -x[0])
    return [c for _, c in scored[:k]]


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


async def _bm25_ranked(q_tokens: list[str], chunks: list[KbChunk], k: int) -> list[tuple[Any, int]]:
    """BM25 排序，返回 [(chunk, 1-based 排名)]；无命中的 chunk 不进榜。"""
    if not q_tokens or not chunks:
        return []
    df: Counter[str] = Counter()
    tokenized: list[tuple[KbChunk, list[str]]] = []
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
    return [(c, i + 1) for i, (_, c) in enumerate(scored[:k])]


async def _load_all() -> tuple[dict[str, KbDoc], list[KbChunk]]:
    async with SessionLocal() as db:
        docs = {d.id: d for d in (await db.execute(select(KbDoc))).scalars().all()}
        chunks = (await db.execute(select(KbChunk).order_by(KbChunk.doc_id, KbChunk.idx))).scalars().all()
    return docs, list(chunks)


async def search_hybrid(query: str, top_k: int = 5) -> dict[str, Any]:
    """混合检索：BM25 + 向量余弦各出一榜，RRF 融合。

    返回 {"hits": [...], "retrieval": {mode, note, vector: {...}}}；
    未配置 embedding / 调用失败 / 无向量数据时退化为纯 BM25 并在 note 里说明。
    """
    from app.core.embeddings import embed_query

    retrieval: dict[str, Any] = {
        "mode": "bm25",
        "note": "",
        "vector": {"available": False, "configured": False, "model": "", "error": "", "covered": 0, "total": 0},
    }
    q_tokens = tokenize(query)
    docs, chunks = await _load_all()
    if not chunks:
        return {"hits": [], "retrieval": retrieval}
    retrieval["vector"]["total"] = len(chunks)

    # 1) BM25 路
    bm25 = await _bm25_ranked(q_tokens, chunks, CANDIDATES)

    # 2) 向量路（可选）
    vec: list[tuple[Any, int]] = []
    qvec, vmeta = await embed_query(query)
    if qvec is not None:
        retrieval["vector"]["configured"] = True
        retrieval["vector"]["model"] = vmeta.get("model", "")
        pairs: list[tuple[Any, np.ndarray]] = []
        for c in chunks:
            arr = _bytes_to_vec(c.embedding)
            if arr is not None:
                pairs.append((c, arr))
        retrieval["vector"]["covered"] = len(pairs)
        if pairs:
            retrieval["vector"]["available"] = True
            vec = [(c, i + 1) for i, c in enumerate(_cosine_ranked(qvec, pairs, CANDIDATES))]
            if len(pairs) < len(chunks):
                missing = len(chunks) - len(pairs)
                retrieval["note"] = f"有 {missing} 个片段还没有向量（可点「重建向量索引」补齐），本次以已有向量参与融合"
        elif not retrieval["note"]:
            retrieval["note"] = "已配置向量模型但还没有任何向量索引：点「重建向量索引」为已有文档补齐"
    else:
        retrieval["vector"]["error"] = vmeta.get("error", "")
        if vmeta.get("available"):
            # 配置了但调用失败：降级 BM25，明确告知
            retrieval["note"] = f"向量检索暂不可用（{vmeta.get('error', '')}），本次退化为关键词检索"

    # 3) RRF 融合
    fused: dict[int, float] = {}
    ranks: dict[int, dict[str, int]] = {}
    for lst, key in ((bm25, "bm25"), (vec, "vec")):
        for c, rank in lst:
            fused[c.id] = fused.get(c.id, 0.0) + 1.0 / (RRF_K + rank)
            ranks.setdefault(c.id, {})[key] = rank
    if vec:
        retrieval["mode"] = "hybrid"
    if not fused:
        return {"hits": [], "retrieval": retrieval}
    docs_map = docs
    ordered_ids = sorted(fused, key=lambda cid: -fused[cid])[:top_k]
    by_id = {c.id: c for c in chunks}
    hits: list[dict[str, Any]] = []
    for cid in ordered_ids:
        c = by_id[cid]
        doc = docs_map.get(c.doc_id)
        hits.append(
            {
                "doc_id": c.doc_id,
                "doc_name": doc.name if doc else "未知文档",
                "chunk": c.idx,
                "text": c.text,
                "score": round(fused[cid], 4),
                "bm25_rank": ranks.get(cid, {}).get("bm25", 0),
                "vec_rank": ranks.get(cid, {}).get("vec", 0),
            }
        )
    return {"hits": hits, "retrieval": retrieval}


async def search(query: str, top_k: int = 5) -> list[dict[str, Any]]:
    """兼容旧调用的入口：只返回融合后的 hits 列表。"""
    res = await search_hybrid(query, top_k)
    return res["hits"]


async def embeddings_status() -> dict[str, Any]:
    """知识库页展示用：向量模型配置状态与已有向量覆盖度。"""
    from app.core.embeddings import get_embedding_config

    cfg = await get_embedding_config()
    async with SessionLocal() as db:
        total = (await db.execute(select(func.count(KbChunk.id)))).scalar() or 0
        covered = (
            await db.execute(select(func.count(KbChunk.id)).where(KbChunk.embedding.is_not(None)))
        ).scalar() or 0
    return {
        "configured": cfg is not None,
        "model": (cfg or {}).get("model", ""),
        "covered": int(covered),
        "total": int(total),
    }


async def rebuild_embeddings() -> dict[str, Any]:
    """为全部 chunk（重新）生成向量；配置缺失或调用失败时返回 error，不做部分写入。"""
    async with SessionLocal() as db:
        chunks = (await db.execute(select(KbChunk).order_by(KbChunk.doc_id, KbChunk.idx))).scalars().all()
        rows = list(chunks)
        if not rows:
            return {"embedded": 0, "total": 0, "error": "知识库里还没有文档"}
        vecs, meta = await _try_embed([c.text for c in rows])
        if vecs is None:
            return {"embedded": 0, "total": len(rows), "error": meta.get("error") or "向量生成失败"}
        for c, v in zip(rows, vecs):
            c.embedding = _vec_to_bytes(v)
        await db.commit()
    _TOKEN_CACHE.clear()
    return {"embedded": len(rows), "total": len(rows), "error": "", "model": meta.get("model", "")}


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
