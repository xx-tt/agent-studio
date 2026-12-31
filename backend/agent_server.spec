# -*- mode: python ; coding: utf-8 -*-
# PyInstaller 打包配置：FastAPI 后端 → onedir（server.exe + _internal）
# 构建命令（用后端 venv 的 python）：
#   python -m PyInstaller --noconfirm --clean agent_server.spec --distpath ../build --workpath ../build/pyi_work
# 产出：build/backend_dist/（server.exe + _internal/）；打包 Electron 时把 frontend/dist
# 复制为 build/backend_dist/frontend_dist（main.py 的 _resolve_frontend_dist 已支持该布局）。

a = Analysis(
    ['server.py'],
    pathex=['.'],
    binaries=[],
    datas=[],
    hiddenimports=[
        # server.py 与 uvicorn 的延迟导入
        'uvicorn', 'uvicorn.logging', 'uvicorn.loops', 'uvicorn.loops.auto',
        'uvicorn.protocols', 'uvicorn.protocols.http', 'uvicorn.protocols.http.auto',
        'uvicorn.protocols.websockets', 'uvicorn.protocols.websockets.auto',
        'uvicorn.lifespan', 'uvicorn.lifespan.on',
        # 数据库
        'aiosqlite', 'sqlalchemy.dialects.sqlite',
        # Agent / 模型
        'langchain', 'langchain_core', 'langchain_openai', 'langgraph', 'langgraph.prebuilt',
        # MCP（app/core/mcp.py 内部延迟导入）
        'mcp', 'mcp.client.stdio', 'mcp.client.session', 'mcp.shared.exceptions',
        'mcp.types', 'anyio', 'httpx_sse', 'sse_starlette',
        # 桌面工具（延迟导入）
        'pywinauto', 'pywinauto.desktop', 'pyautogui', 'pyperclip', 'mss',
        # 浏览器工具（延迟导入；驱动系统 Edge）
        'playwright.async_api',
        # 生成物
        'docx', 'openpyxl', 'pptx', 'reportlab', 'matplotlib', 'pypdf', 'pandas', 'numpy',
        # 加密 / 网络
        'cryptography', 'cryptography.fernet', 'websockets',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        'tkinter', 'PySide6', 'PyQt5', 'PyQt6', 'IPython', 'pytest', 'jupyter',
        'torch', 'transformers', 'sklearn', 'scipy',
    ],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='server',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    disable_windowed_traceback=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name='backend_dist',
)
