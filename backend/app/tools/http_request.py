from __future__ import annotations

import asyncio
import ipaddress
import socket
from typing import Literal
from urllib.parse import urljoin, urlparse

import httpx
from pydantic import BaseModel, Field

from app.tools.base import ToolSpec, register
from app.tools.result import fail, ok

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
MAX_BYTES = 80000
TEXT_TYPES = ("text/", "application/json", "application/xml", "application/javascript")


class HttpRequestArgs(BaseModel):
    url: str = Field(description="http:// 或 https:// 开头的完整地址")
    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD"] = Field(
        default="GET", description="请求方法，默认 GET"
    )
    headers: dict[str, str] | None = Field(default=None, description="可选，自定义请求头")
    body: str | None = Field(default=None, description="可选，请求体文本（JSON / 表单字符串）")
    max_chars: int = Field(default=4000, ge=200, le=20000, description="返回正文的最大字符数")
    timeout: int = Field(default=15, ge=1, le=30, description="超时秒数")


def _assert_public_url(url: str) -> None:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise ValueError("只支持 http / https 地址")
    host = parsed.hostname
    if not host:
        raise ValueError("地址缺少主机名")
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    infos = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
    if not infos:
        raise ValueError(f"域名无法解析：{host}")
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_reserved
            or ip.is_multicast
            or ip.is_unspecified
        ):
            raise ValueError(f"拒绝访问内网或保留地址：{host} -> {ip}")


async def run(args: HttpRequestArgs) -> str:
    url = args.url.strip()
    method = args.method.upper()
    timeout = httpx.Timeout(args.timeout)
    from urllib.parse import urlparse

    host = (urlparse(url).hostname or "").lower()
    # 首次访问某个域名前必须请求用户批准（同一会话内同一域名只问一次）；没有交互上下文就无法批准
    try:
        from app.core import governance
        from app.core.context import current_ctx

        ctx = current_ctx()
        approved = await governance.host_approved(ctx.session_id, host) if (ctx is not None and host) else False
        if host and not approved:
            if ctx is None:
                return fail(
                    f"访问新域名 {host} 需要用户确认；当前不是交互式会话，无法请求批准",
                    code="approval_required",
                    data={"url": url, "host": host},
                )
            dec = await ctx.ask(
                kind="network",
                title=f"联网访问新网站 {host}",
                summary=f"将发起 {method} 请求：{url}",
                payload={"url": url, "host": host, "note": "只访问公网地址（内网/本机地址会被拒绝）；同一会话内同一域名再次访问不再询问。"},
                permission="联网",
                method=f"http_request(method={method}, url={url})",
                next_step=f"访问 {host} 并读取返回内容",
                how=url,
                risk="high",
            )
            if dec.get("decision") != "approve":
                return fail("请求未执行：用户拒绝联网访问该域名", code="approval_denied", data={"url": url, "host": host})
            await governance.approve_host(ctx.session_id, host)
    except Exception as exc:  # noqa: BLE001
        if exc.__class__.__name__ == "CancelledError":
            raise
        return fail(f"请求未执行：{exc}", code="request_failed", data={"url": url})

    try:
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
            redirects = 0
            while True:
                await asyncio.to_thread(_assert_public_url, url)
                headers = {"User-Agent": UA, "Accept": "*/*", **(args.headers or {})}
                req = client.build_request(
                    method,
                    url,
                    headers=headers,
                    content=args.body.encode("utf-8") if args.body else None,
                )
                resp = await client.send(req, stream=True)
                location = resp.headers.get("location")
                if resp.status_code in (301, 302, 303, 307, 308) and location:
                    await resp.aclose()
                    redirects += 1
                    if redirects > 4:
                        return fail("请求失败：重定向次数过多", code="too_many_redirects", data={"url": url, "redirects": redirects})
                    url = urljoin(str(resp.url), location)
                    if resp.status_code == 303:
                        method = "GET"
                        args.body = None
                    continue
                break

            content_type = resp.headers.get("content-type", "")
            chunks: list[bytes] = []
            total = 0
            async for chunk in resp.aiter_bytes():
                chunks.append(chunk)
                total += len(chunk)
                if total >= MAX_BYTES:
                    break
            await resp.aclose()
    except ValueError as exc:
        return fail(f"请求失败：{exc}", code="invalid_url", data={"url": url})
    except httpx.TimeoutException:
        return fail(f"请求失败：超时（>{args.timeout}s）", code="timeout", data={"url": url, "timeout": args.timeout})
    except httpx.HTTPError as exc:
        return fail(f"请求失败：{type(exc).__name__} {str(exc)[:200]}", code="request_failed", data={"url": url})

    raw = b"".join(chunks)[:MAX_BYTES]
    head = f"{method} {url} -> HTTP {resp.status_code}"
    if resp.reason_phrase:
        head += f" {resp.reason_phrase}"
    head += f" | {content_type or 'unknown type'} | {total}B"
    body_truncated = total > MAX_BYTES
    if body_truncated:
        head += f"（已截断至 {MAX_BYTES}B）"
    data = {
        "url": url,
        "status": resp.status_code,
        "content_type": content_type,
        "bytes": total,
        "text": "",
    }
    if method == "HEAD" or not raw:
        return ok(head, data, truncated=body_truncated)
    if content_type and not any(content_type.startswith(t) for t in TEXT_TYPES):
        head += "\n（非文本内容，未返回正文）"
        return ok(head, data, truncated=body_truncated)

    text = raw.decode(resp.encoding or "utf-8", "replace")
    truncated = body_truncated
    if len(text) > args.max_chars:
        text = text[: args.max_chars]
        truncated = True
    data["text"] = text
    return ok(head, data, truncated=truncated)


register(
    ToolSpec(
        name="http_request",
        display_name="HTTP 请求",
        description=(
            "对公网地址发起 HTTP 请求（GET/POST/PUT/PATCH/DELETE/HEAD），返回状态码、Content-Type 与正文（文本/JSON，max_chars 200-20000 默认 4000，超时 1-30 秒默认 15）。"
            "适合读取接口 JSON、抓取搜索结果的网页正文；GET/HEAD 首次访问新域名弹批准卡（同会话同域名只问一次），"
            "POST/PUT/PATCH/DELETE 或带 body 会额外触发外发风险确认，发送个人信息前先 pii_scan。"
            "内网、本机与保留地址硬拒绝，重定向最多 4 次，非文本正文不返回。"
            "失败码：approval_denied / invalid_url / timeout / too_many_redirects / request_failed。"
        ),
        category="net",
        args_model=HttpRequestArgs,
        handler=run,
        danger=True,
    )
)
