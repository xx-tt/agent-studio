from __future__ import annotations

import os
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


def _default_data_dir() -> Path:
    """便携模式：默认把数据放在应用根目录的 data/ 下，Agent 产生的一切都留在安装目录内。

    只有脱离项目布局单独运行（找不到 backend/ 与 frontend/ 或 desktop/ 同级目录）时，
    才退回旧的用户目录（%APPDATA%/agent-studio）。
    """
    import sys

    here = Path(__file__).resolve()
    # 源码布局：<root>/backend/app/core/config.py → parents[3] 即 <root>
    if len(here.parents) > 3:
        root = here.parents[3]
        if (root / "backend").is_dir() and ((root / "frontend").is_dir() or (root / "desktop").is_dir()):
            return root / "data"
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent / "data"
    appdata = os.environ.get("APPDATA")
    if appdata:
        return Path(appdata) / "agent-studio"
    return Path.home() / ".agent-studio"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="AGENT_", extra="ignore")

    app_name: str = "Agent 测试版"
    version: str = "0.6.0"

    data_dir: Path = Field(default_factory=_default_data_dir)
    launch_token: str = ""
    cors_origins: list[str] = [
        "http://127.0.0.1:5173",
        "http://localhost:5173",
    ]

    # 可选的 .env 兜底模型配置（设置页里存库的优先）
    llm_base_url: str = ""
    llm_api_key: str = ""
    llm_model: str = ""

    @property
    def db_path(self) -> Path:
        return self.data_dir / "app.db"

    @property
    def uploads_dir(self) -> Path:
        return self.data_dir / "uploads"

    @property
    def chroma_dir(self) -> Path:
        return self.data_dir / "chroma"

    @property
    def models_dir(self) -> Path:
        return self.data_dir / "models"

    @property
    def logs_dir(self) -> Path:
        return self.data_dir / "logs"

    @property
    def secret_key_path(self) -> Path:
        return self.data_dir / "secret.key"

    @property
    def workspace_dir(self) -> Path:
        """默认工作区：应用数据目录下的 workspace，只有这个目录默认对 Agent 开放。"""
        return self.data_dir / "workspace"

    @property
    def backups_dir(self) -> Path:
        return self.data_dir / "backups"

    @property
    def trash_dir(self) -> Path:
        """文件侧栏删除的文件暂存区，误删可一键恢复。"""
        return self.data_dir / "trash"

    @property
    def browser_profile_dir(self) -> Path:
        return self.data_dir / "browser_profile"

    @property
    def kb_uploads_dir(self) -> Path:
        return self.uploads_dir / "kb"

    def ensure_dirs(self) -> None:
        for d in (
            self.data_dir,
            self.uploads_dir,
            self.chroma_dir,
            self.models_dir,
            self.logs_dir,
            self.workspace_dir,
            self.backups_dir,
            self.kb_uploads_dir,
        ):
            d.mkdir(parents=True, exist_ok=True)


settings = Settings()
