"""视觉模型：把本地图片（截图、照片等）交给已配置的视觉模型转成文字描述。

输入框里附加的图片（例如「截屏」生成的 PNG）在对话开始前调用 `describe_image`，
把画面内容描述注入系统上下文；没有配置视觉模型时返回降级说明，不影响正常对话。
"""

from __future__ import annotations

import base64
from pathlib import Path
from typing import Any

IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif")
MAX_IMAGE_BYTES = 12 * 1024 * 1024

ATTACH_IMAGE_PROMPT = (
    "你在帮一个 AI Agent 读取用户随消息附上的图片（可能是屏幕截图、报错界面、表格、文档照片或设计稿）。"
    "请用中文客观描述图片内容：先用一句话概括这是什么画面，再逐条列出其中可见的关键文字、数字、按钮/标题、"
    "错误信息与状态；如果是表格或界面，说明行列/区域结构。看不清或不确定的部分明确标注不确定，不要臆测。"
    "总长不超过 700 字。"
)


def _mime_for(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in (".jpg", ".jpeg"):
        return "image/jpeg"
    if ext == ".webp":
        return "image/webp"
    if ext == ".gif":
        return "image/gif"
    if ext == ".bmp":
        return "image/bmp"
    return "image/png"


async def describe_image(path: str | Path, *, prompt: str | None = None, max_chars: int = 1200) -> dict[str, Any]:
    """调用视觉模型描述一张本地图片；不可用或失败时返回 {"available": False, "reason": ...}。"""
    p = Path(path)
    if not p.is_file():
        return {"available": False, "reason": "图片文件不存在"}
    if p.suffix.lower() not in IMAGE_EXTS:
        return {"available": False, "reason": "不是支持的图片格式"}
    if p.stat().st_size > MAX_IMAGE_BYTES:
        return {"available": False, "reason": "图片超过 12MB，视觉模型无法处理"}
    try:
        from sqlalchemy import select

        from app.core.security import decrypt_secret
        from app.db.models import ModelConfig
        from app.db.session import SessionLocal
        from app.llm.gateway import ChatTarget, build_chat_model

        async with SessionLocal() as db:
            row = (
                await db.execute(
                    select(ModelConfig)
                    .where(ModelConfig.kind == "vision")
                    .order_by(ModelConfig.is_default.desc(), ModelConfig.id.asc())
                    .limit(1)
                )
            ).scalar_one_or_none()
        if row is None:
            return {"available": False, "reason": "尚未配置视觉模型"}
        api_key = decrypt_secret(row.api_key_enc) if row.api_key_enc else ""
        model = build_chat_model(ChatTarget(base_url=row.base_url, api_key=api_key, model=row.model), temperature=0.1)
        b64 = base64.b64encode(p.read_bytes()).decode("ascii")
        from langchain_core.messages import HumanMessage

        msg = HumanMessage(
            content=[
                {"type": "text", "text": prompt or ATTACH_IMAGE_PROMPT},
                {"type": "image_url", "image_url": {"url": f"data:{_mime_for(p)};base64,{b64}"}},
            ]
        )
        res = await model.ainvoke([msg])
        text = str(getattr(res, "content", "") or "").strip()
        if not text:
            return {"available": False, "reason": f"视觉模型 {row.model} 返回了空描述"}
        return {"available": True, "model": row.model, "description": text[:max_chars]}
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "reason": f"视觉模型调用失败（{type(exc).__name__}: {str(exc)[:160]}）"}


__all__ = ["ATTACH_IMAGE_PROMPT", "IMAGE_EXTS", "describe_image"]
