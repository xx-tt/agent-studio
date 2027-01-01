from __future__ import annotations

import time
from typing import Literal

import httpx
from bs4 import BeautifulSoup
from pydantic import BaseModel, Field

from app.tools.base import ToolSpec, register
from app.tools.result import fail, ok

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
HEADERS = {
    "User-Agent": UA,
    "Accept-Language": "zh-CN,zh;q=0.9",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}


class WebSearchArgs(BaseModel):
    query: str = Field(description="搜索关键词，中文或英文均可")
    max_results: int = Field(default=5, ge=1, le=10, description="返回结果条数，1-10，默认 5")
    engine: Literal["auto", "bing", "so360"] = Field(
        default="auto", description="搜索引擎：auto 先必应中国、失败后降级 360"
    )


async def _bing(query: str, limit: int) -> list[dict]:
    async with httpx.AsyncClient(headers=HEADERS, timeout=12, follow_redirects=True) as client:
        resp = await client.get(
            "https://cn.bing.com/search",
            params={"q": query, "setlang": "zh-CN", "cc": "CN", "count": str(limit)},
        )
        resp.raise_for_status()
        html = resp.text
    soup = BeautifulSoup(html, "html.parser")
    out: list[dict] = []
    for li in soup.select("li.b_algo"):
        a = li.select_one("h2 a")
        if a is None or not a.get("href"):
            continue
        cap = li.select_one(".b_caption p") or li.select_one("p")
        out.append(
            {
                "title": a.get_text(" ", strip=True),
                "url": a["href"],
                "snippet": cap.get_text(" ", strip=True) if cap else "",
            }
        )
        if len(out) >= limit:
            break
    return out


async def _so360(query: str, limit: int) -> list[dict]:
    async with httpx.AsyncClient(headers=HEADERS, timeout=12, follow_redirects=True) as client:
        resp = await client.get("https://www.so.com/s", params={"q": query})
        resp.raise_for_status()
        html = resp.text
    soup = BeautifulSoup(html, "html.parser")
    out: list[dict] = []
    for li in soup.select("li.res-list"):
        a = li.select_one("h3 a")
        if a is None or not a.get("href"):
            continue
        desc = li.select_one(".res-desc") or li.select_one("p.res-desc") or li.select_one("p")
        out.append(
            {
                "title": a.get_text(" ", strip=True),
                "url": a["href"],
                "snippet": desc.get_text(" ", strip=True) if desc else "",
            }
        )
        if len(out) >= limit:
            break
    return out


def _format(query: str, engine: str, items: list[dict]) -> tuple[str, bool]:
    lines = [f"搜索「{query}」（来源：{engine}，共 {len(items)} 条）"]
    for i, it in enumerate(items, 1):
        lines.append(f"{i}. {it['title']}\n   {it['url']}\n   {it['snippet'][:300]}")
    text = "\n".join(lines)
    truncated = len(text) > 4000
    return text[:4000], truncated


async def run(args: WebSearchArgs) -> str:
    query = args.query.strip()
    if not query:
        return fail("搜索失败：关键词为空", code="invalid_args")
    engines: list[tuple[str, callable]] = []
    if args.engine in ("auto", "bing"):
        engines.append(("必应中国", _bing))
    if args.engine in ("auto", "so360"):
        engines.append(("360搜索", _so360))

    errors: list[str] = []
    for label, fn in engines:
        started = time.perf_counter()
        try:
            items = await fn(query, args.max_results)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{label}: {type(exc).__name__} {str(exc)[:100]}")
            continue
        if items:
            text, truncated = _format(query, f"{label} {time.perf_counter() - started:.1f}s", items)
            return ok(
                f"搜索「{query}」找到 {len(items)} 条结果" + ("（内容较长已截断）" if truncated else ""),
                {"query": query, "engine": label, "items": items, "count": len(items), "text": text},
                truncated=truncated,
            )
        errors.append(f"{label}: 没有解析到结果")
    return fail("搜索失败：" + "；".join(errors), code="search_failed", data={"query": query, "errors": errors})


register(
    ToolSpec(
        name="web_search",
        display_name="联网搜索",
        description=(
            "联网搜索网页并返回标题、链接与摘要（每条最多 300 字），需要最新信息、事实核对、查资料时使用。"
            "engine=auto（默认）先查必应中国，失败或无结果自动降级 360 搜索，可指定 bing / so360；"
            "max_results 1-10 默认 5。摘要不足以回答时，用 http_request 打开具体链接读全文。"
            "仅返回搜索结果，不保证网页内容真实，引用事实时核对来源；失败 code=search_failed。"
        ),
        category="search",
        args_model=WebSearchArgs,
        handler=run,
    )
)
