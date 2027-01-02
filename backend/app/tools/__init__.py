from __future__ import annotations

from app.tools import base  # noqa: F401

# 导入即注册内置工具
from app.tools import (  # noqa: F401
    app_launch_tool,
    app_tools,
    artifact_tool,
    browser_tool,
    calculator,
    desktop_tool,
    docx_edit,
    fs_tools,
    http_request,
    kb_tool,
    memory_tools,
    plan_tools,
    python_exec,
    risk_tools,
    setup_tools,
    shell_tool,
    skill_tool,
    verify_tool,
    vision_tool,
    web_search,
)

setup_tools.register_setup_tools()
app_tools.register_app_tools()

__all__ = ["base"]
