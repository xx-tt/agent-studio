"""一体化安装包构建脚本（Windows）。

流程：前端 build → PyInstaller 打包后端 → 复制前端资源 → electron-builder 出 NSIS 安装包。
产物：build/installer/AgentStudio-Setup-<版本>.exe（双击安装，免装 Python / Node）。

用法（任意有依赖的 Python 均可，PyInstaller 用后端 venv 里的）：
    python scripts/build_installer.py
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
FRONTEND = ROOT / "frontend"
DESKTOP = ROOT / "desktop"
BUILD = ROOT / "build"
DIST = BUILD / "backend_dist"
INSTALLER = BUILD / "installer"

MIRRORS = {
    "ELECTRON_MIRROR": "https://npmmirror.com/mirrors/electron/",
    "ELECTRON_BUILDER_BINARIES_MIRROR": "https://npmmirror.com/mirrors/electron-builder-binaries/",
}


def read_version() -> str:
    """版本号统一取自 backend/app/core/config.py，避免各脚本写死不一致。"""
    cfg = BACKEND / "app" / "core" / "config.py"
    try:
        m = re.search(r'version://s*str//s*=//s*"([^"]+)"', cfg.read_text(encoding="utf-8"))
        if m:
            return m.group(1)
    except Exception:
        pass
    return "0.7.0"

def find_venv_python() -> Path:
    candidates = [
        BACKEND / ".venv" / "Scripts" / "python.exe",
        Path(r"D:\AgentTest\backend\.venv\Scripts\python.exe"),
    ]
    for c in candidates:
        if c.is_file():
            return c
    return Path(sys.executable)


def run(cmd: list[str], cwd: Path, env_extra: dict[str, str] | None = None, label: str = "") -> None:
    env = {**os.environ, **(env_extra or {})}
    print(f"\n=== {label or ' '.join(cmd)} ===", flush=True)
    proc = subprocess.run(cmd, cwd=str(cwd), env=env)
    if proc.returncode != 0:
        raise SystemExit(f"[失败] {label}（exit {proc.returncode}）")


def main() -> int:
    version = read_version()
    venv_py = find_venv_python()
    npm = "npm.cmd" if os.name == "nt" else "npm"
    npx = "npx.cmd" if os.name == "nt" else "npx"
    print(f"venv python: {venv_py}")

    # 1) 前端构建
    run([npm, "run", "build"], cwd=FRONTEND, label="1/4 前端构建")
    if not (FRONTEND / "dist" / "index.html").is_file():
        raise SystemExit("[失败] 前端 dist 未生成")

    # 2) PyInstaller 打包后端
    run(
        [str(venv_py), "-m", "PyInstaller", "--noconfirm", "--clean", "agent_server.spec",
         "--distpath", str(BUILD), "--workpath", str(BUILD / "pyi_work")],
        cwd=BACKEND,
        label="2/4 PyInstaller 打包后端",
    )
    if not (DIST / "server.exe").is_file():
        raise SystemExit("[失败] backend_dist/server.exe 未生成")

    # 3) 前端资源随包（main.py 会解析 server.exe 同级 frontend_dist）
    if (DIST / "frontend_dist").exists():
        shutil.rmtree(DIST / "frontend_dist")
    shutil.copytree(FRONTEND / "dist", DIST / "frontend_dist")
    print("3/4 前端资源已复制到 backend_dist/frontend_dist", flush=True)

    # 4) electron-builder 出安装包
    run([npx, "electron-builder", "--win", "nsis"], cwd=DESKTOP, env_extra=MIRRORS, label="4/4 electron-builder")

    out = INSTALLER / f"AgentStudio-Setup-{version}.exe"
    print("\n=== 完成 ===")
    print(f"安装包: {out}" + (" ✔" if out.is_file() else "（未找到，检查上方日志）"))
    return 0 if out.is_file() else 1


if __name__ == "__main__":
    raise SystemExit(main())
