from __future__ import annotations

import uuid
from pathlib import Path

from fastapi import APIRouter, File, HTTPException, UploadFile
from pydantic import BaseModel, Field

from app.core import kb
from app.core.config import settings
from app.core.extract import ExtractError, extract_document
from app.core.workspace import WorkspaceError, load_roots, rel_display, resolve_in_roots

router = APIRouter(prefix="/kb", tags=["kb"])

MAX_UPLOAD = 30 * 1024 * 1024
MAX_TEXT = 600_000


@router.get("/documents")
async def list_documents() -> list[dict]:
    return await kb.list_documents()


@router.post("/documents/upload", status_code=201)
async def upload_document(file: UploadFile = File(...)) -> dict:
    raw = await file.read()
    if not raw:
        raise HTTPException(400, "文件为空")
    if len(raw) > MAX_UPLOAD:
        raise HTTPException(400, "文件超过 30MB 限制")
    name = (file.filename or "未命名文件").strip().replace("\\", "/").split("/")[-1] or "未命名文件"
    suffix = Path(name).suffix.lower()
    settings.kb_uploads_dir.mkdir(parents=True, exist_ok=True)
    saved = settings.kb_uploads_dir / f"{uuid.uuid4().hex[:10]}_{name}"
    saved.write_bytes(raw)
    try:
        doc = extract_document(saved, max_rows=200)
        text = doc["text"][:MAX_TEXT]
    except ExtractError as exc:
        raise HTTPException(400, f"解析失败：{exc}") from exc
    if not text.strip():
        raise HTTPException(400, "没有从文件里提取到文字（可能是扫描件或空文档）")
    try:
        return await kb.index_document(name, text, source=f"upload:{saved.name}", size=len(raw))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


class FromWorkspaceIn(BaseModel):
    path: str = Field(min_length=1)


@router.post("/documents/from-workspace", status_code=201)
async def add_from_workspace(body: FromWorkspaceIn) -> dict:
    try:
        root, roots = await load_roots()
        target = resolve_in_roots(body.path, roots, must_exist=True)
    except WorkspaceError as exc:
        raise HTTPException(403, str(exc)) from exc
    if not target.is_file():
        raise HTTPException(400, "不是文件")
    try:
        doc = extract_document(target, max_rows=200)
        text = doc["text"][:MAX_TEXT]
    except ExtractError as exc:
        raise HTTPException(400, f"解析失败：{exc}") from exc
    if not text.strip():
        raise HTTPException(400, "没有从文件里提取到文字")
    name = rel_display(target, root).replace("/", "／")
    try:
        return await kb.index_document(Path(name).name, text, source=str(target), size=target.stat().st_size)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.delete("/documents/{doc_id}", status_code=204)
async def delete_document(doc_id: str) -> None:
    ok = await kb.delete_document(doc_id)
    if not ok:
        raise HTTPException(404, "文档不存在")


class SearchIn(BaseModel):
    query: str = Field(min_length=1)
    top_k: int = Field(default=5, ge=1, le=15)


@router.post("/search")
async def search(body: SearchIn) -> dict:
    res = await kb.search_hybrid(body.query, body.top_k)
    results = [
        {
            "n": i,
            "doc_id": h["doc_id"],
            "doc": h["doc_name"],
            "chunk": h["chunk"] + 1,
            "text": h["text"],
            "score": h["score"],
        }
        for i, h in enumerate(res["hits"], 1)
    ]
    return {
        "query": body.query,
        "results": results,
        "count": len(results),
        "retrieval": res.get("retrieval", {}),
    }


@router.get("/embeddings/status")
async def embeddings_status() -> dict:
    return await kb.embeddings_status()


@router.post("/embeddings/rebuild")
async def rebuild_embeddings() -> dict:
    res = await kb.rebuild_embeddings()
    if res.get("error"):
        raise HTTPException(400, res["error"])
    return res
