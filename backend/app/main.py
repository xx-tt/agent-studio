from __future__ import annotations

import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import APIRouter, Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.api import chat, health, kb as kb_api, sessions, workflows as workflows_api
from app.api import governance as governance_api
from app.api import mcp as mcp_api
from app.api import assistant as assistant_api
from app.api import setup as setup_api
from app.api import settings as settings_api
from app.api import skills as skills_api
from app.api import tools as tools_api
from app.api import workspace as workspace_api
from app.core.config import settings
from app.core.deps import require_token
from app.db.session import init_db


def _resolve_frontend_dist() -> Path | None:
    candidates: list[Path] = []
    env_dir = os.environ.get("AGENT_FRONTEND_DIST", "").strip()
    if env_dir:
        candidates.append(Path(env_dir))
    here = Path(__file__).resolve()
    # 仓库布局：<repo>/backend/app/main.py
    candidates.append(here.parents[2] / "frontend" / "dist")
    # 打包后布局：server.exe 同级 frontend_dist / _MEIPASS/frontend_dist
    candidates.append(Path(sys.executable).resolve().parent / "frontend_dist")
    meipass = getattr(sys, "_MEIPASS", "")
    if meipass:
        candidates.append(Path(meipass) / "frontend_dist")
    for c in candidates:
        if (c / "index.html").is_file():
            return c
    return None


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings.ensure_dirs()
    await init_db()
    yield
    try:
        from app.core.mcp import shutdown_all

        await shutdown_all()
    except Exception:  # noqa: BLE001
        pass
    try:
        from app.tools.browser_tool import shutdown_browser

        await shutdown_browser()
    except Exception:  # noqa: BLE001
        pass


app = FastAPI(title=settings.app_name, version=settings.version, lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

api = APIRouter(prefix="/api")
api.include_router(health.router)
protected = [Depends(require_token)]
api.include_router(sessions.router, dependencies=protected)
api.include_router(chat.router, dependencies=protected)
api.include_router(settings_api.router, dependencies=protected)
api.include_router(tools_api.router, dependencies=protected)
api.include_router(workspace_api.router, dependencies=protected)
api.include_router(workflows_api.router, dependencies=protected)
api.include_router(skills_api.router, dependencies=protected)
api.include_router(mcp_api.router, dependencies=protected)
api.include_router(kb_api.router, dependencies=protected)
api.include_router(setup_api.router, dependencies=protected)
api.include_router(assistant_api.router, dependencies=protected)
api.include_router(governance_api.router, dependencies=protected)
app.include_router(api)

_dist = _resolve_frontend_dist()

if _dist is not None:
    _assets = _dist / "assets"
    if _assets.is_dir():
        app.mount("/assets", StaticFiles(directory=_assets), name="assets")
    _dist_resolved = _dist.resolve()

    @app.get("/{full_path:path}", include_in_schema=False)
    async def spa_fallback(full_path: str):
        if full_path == "api" or full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="Not Found")
        candidate = (_dist / full_path).resolve()
        if full_path and candidate.is_file() and candidate.is_relative_to(_dist_resolved):
            return FileResponse(candidate)
        return FileResponse(_dist / "index.html")

else:

    @app.get("/", include_in_schema=False)
    async def root_hint():
        return {"message": "frontend/dist 不存在，请先在 frontend 目录执行 npm run build"}
