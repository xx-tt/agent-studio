"""工具返回值的统一结构化信封。

所有工具（包括早期的 web_search / http_request / calculator / python_exec）都必须返回同一结构：
    { ok, summary, data, truncated, error, code }
- 成功：ok=true、error=""、code=""；
- 失败：ok=false、error=可读原因、code=机器可判断的错误码（模型据此决定重试 / 换参数 / 换方案）；
- truncated=true 表示内容被截断，data 里带下一页/原文存档信息。
模型看到的是 JSON 字符串；前端解析同一份 JSON 渲染摘要、截断标记和专属卡片。
"""

from __future__ import annotations

import json
from typing import Any


def ok(summary: str, data: dict[str, Any] | None = None, *, truncated: bool = False) -> str:
    env: dict[str, Any] = {
        "ok": True,
        "summary": summary,
        "data": data or {},
        "truncated": bool(truncated),
        "error": "",
        "code": "",
    }
    return json.dumps(env, ensure_ascii=False, default=str)


def fail(
    message: str,
    *,
    code: str = "error",
    data: dict[str, Any] | None = None,
    truncated: bool = False,
) -> str:
    env: dict[str, Any] = {
        "ok": False,
        "summary": message,
        "data": data or {},
        "truncated": bool(truncated),
        "error": message,
        "code": code,
    }
    return json.dumps(env, ensure_ascii=False, default=str)


def parse_result(text: str) -> dict[str, Any] | None:
    """解析工具输出信封；非信封文本返回 None。"""
    if not isinstance(text, str) or not text.lstrip().startswith("{"):
        return None
    try:
        obj = json.loads(text)
    except Exception:  # noqa: BLE001
        return None
    if isinstance(obj, dict) and "ok" in obj and "summary" in obj:
        return obj
    return None


def summarize_output(text: str, limit: int = 120) -> str:
    env = parse_result(text)
    if env is not None:
        s = str(env.get("summary") or "")
    else:
        s = " ".join(str(text or "").split())
    return s[:limit] + ("…" if len(s) > limit else "")
