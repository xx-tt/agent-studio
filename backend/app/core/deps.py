from __future__ import annotations

from fastapi import Header, HTTPException, status

from app.core.config import settings


async def require_token(x_local_token: str | None = Header(default=None)) -> None:
    """桌面端启动时会生成一次性 LAUNCH_TOKEN；开发模式（无 token）直接放行。"""
    expected = settings.launch_token
    if expected and x_local_token != expected:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="无效的本地访问令牌",
        )
