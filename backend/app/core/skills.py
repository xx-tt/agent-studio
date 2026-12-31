"""技能库：可复用的步骤提示词（prompt）或可执行函数（code）。

- prompt 技能：一段带 {参数} 占位符的步骤提示词模板，工作流步骤引用后运行时拼入参考做法。
- code 技能：`def run(args: dict)` 形式的 Python 源码，注册成工具 `skill_<slug>`
  供 Agent 在对话 / 工作流里直接调用；每次执行在隔离子进程里跑，带超时与输出截断。

所有技能都只存本机数据库；技能文件与数据库同生命周期。
"""

from __future__ import annotations

import ast
import asyncio
import json
import os
import re
import shutil
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, ValidationError, create_model
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.db.models import Skill
from app.tools.base import _REGISTRY, ToolSpec, register, unregister
from app.tools.python_exec import _kill_tree, _python_exe
from app.tools.result import fail, ok

SKILL_TOOL_PREFIX = "skill_"
SLUG_RE = re.compile(r"^[a-z][a-z0-9_]{1,31}$")
MAX_CODE_CHARS = 12000
MAX_PROMPT_CHARS = 4000

# 技能代码里禁止出现的高风险写法（拦截系统命令、删文件、外连等，避免生成/误用的技能搞破坏）
BLOCKED_CODE: list[tuple[str, str]] = [
    (r"\bsubprocess\b", "subprocess"),
    (r"\bos\.system\b", "os.system"),
    (r"\bos\.popen\b", "os.popen"),
    (r"\bshutil\.rmtree\b", "shutil.rmtree"),
    (r"\bos\.(?:remove|unlink|rmdir|removedirs)\b", "删除文件"),
    (r"\bctypes\b", "ctypes"),
    (r"\bsocket\b", "socket"),
    (r"\bwebbrowser\b", "webbrowser"),
]

# skill_<slug> 工具的注册指纹：指纹不变就不重复注册，避免每次查询都重建工具
_SKILL_SIG: dict[str, tuple] = {}

_HARNESS = '''import json
import os
import sys
import traceback


def main():
    try:
        raw = sys.stdin.read()
        try:
            args = json.loads(raw or "{}")
            if not isinstance(args, dict):
                args = {"value": args}
        except Exception:
            args = {}
        here = os.path.dirname(os.path.abspath(__file__))
        with open(os.path.join(here, "skill_main.py"), encoding="utf-8") as f:
            src = f.read()
        ns = {"__name__": "skill_main", "__file__": os.path.join(here, "skill_main.py")}
        exec(compile(src, "skill_main.py", "exec"), ns)
        fn = ns.get("run")
        if not callable(fn):
            print(json.dumps({"ok": False, "error": "技能代码缺少 run(args) 函数"}, ensure_ascii=False))
            return
        result = fn(args)
        print(json.dumps({"ok": True, "result": result}, ensure_ascii=False, default=str))
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({
            "ok": False,
            "error": f"{type(exc).__name__}: {exc}",
            "traceback": traceback.format_exc()[-1800:],
        }, ensure_ascii=False))


main()
'''


def _loads(raw: Any, default: Any) -> Any:
    if isinstance(raw, (list, dict)):
        return raw
    try:
        val = json.loads(raw or "null")
        return val if val is not None else default
    except Exception:  # noqa: BLE001
        return default


def _dumps(val: Any) -> str:
    return json.dumps(val, ensure_ascii=False, default=str)


def _one_line(value: Any, limit: int) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()[:limit]


def normalize_params(raw: Any) -> list[dict[str, str]]:
    """参数统一成 [{name, desc, default}]，名称为合法标识符（支持中文）。"""
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    items: Any = raw
    if isinstance(items, str):
        try:
            items = json.loads(items)
        except Exception:  # noqa: BLE001
            items = []
    if not isinstance(items, list):
        items = []
    for item in items:
        if isinstance(item, str):
            name, desc, default = item.strip(), "", ""
        elif isinstance(item, dict):
            name = str(item.get("name") or "").strip()
            desc = _one_line(item.get("desc") or item.get("description") or "", 160)
            dv = item.get("default")
            default = "" if dv is None else str(dv).strip()[:120]
        else:
            continue
        name = name.strip().lstrip("{").rstrip("}").strip()
        if "=" in name and "{" in str(item):
            name = name.split("=", 1)[0].strip()
        if not name or name in seen:
            continue
        if not name.isidentifier():
            continue
        seen.add(name)
        out.append({"name": name[:32], "desc": desc, "default": default})
    return out[:12]


def scan_code_blocked(code: str) -> str:
    for pattern, label in BLOCKED_CODE:
        if re.search(pattern, code or ""):
            return label
    return ""


def _check_code(code: str) -> list[str]:
    """检查代码技能：能编译、定义了 run、没有高风险写法。"""
    errors: list[str] = []
    src = (code or "").strip()
    if not src:
        return ["代码技能需要填写 Python 代码（定义 def run(args: dict)）"]
    if len(src) > MAX_CODE_CHARS:
        errors.append(f"代码太长（{len(src)} 字符，上限 {MAX_CODE_CHARS}）")
    try:
        tree = ast.parse(src)
    except SyntaxError as exc:
        return [f"代码有语法错误：第 {exc.lineno} 行 {exc.msg}"]
    has_run = any(isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == "run" for n in tree.body)
    if not has_run:
        errors.append("代码技能必须定义 run(args: dict) 函数并 return 结果")
    blocked = scan_code_blocked(src)
    if blocked:
        errors.append(f"代码里有被禁止的写法：{blocked}（技能在隔离子进程里运行，不允许起子进程/删文件/外连）")
    return errors


def clean_payload(data: dict[str, Any], *, allow_slug: str = "") -> tuple[dict[str, Any], list[str]]:
    """校验并规整一个技能的输入，返回 (cleaned, errors)。"""
    errors: list[str] = []
    name = _one_line(data.get("name"), 40)
    if not name:
        errors.append("缺少技能名称 name")
    kind = str(data.get("kind") or "prompt").strip().lower()
    if kind not in ("prompt", "code"):
        errors.append("kind 只能是 prompt 或 code")
        kind = "prompt"
    prompt = str(data.get("prompt") or "").strip()[:MAX_PROMPT_CHARS]
    code = str(data.get("code") or "").strip()[:MAX_CODE_CHARS]
    description = _one_line(data.get("description"), 400)
    if kind == "prompt":
        if len(prompt) < 8:
            errors.append("提示词技能需要填写 prompt（至少 8 个字，写清这一步怎么做）")
        code = ""
        if not description and prompt:
            description = _one_line(prompt, 80)
    else:
        errors.extend(_check_code(code))
        prompt = prompt[:400]
        if not description:
            description = _one_line(f"代码技能：{name}", 80)
    raw_params = data.get("params")
    if isinstance(raw_params, str):
        try:
            raw_params = json.loads(raw_params)
        except Exception:  # noqa: BLE001
            raw_params = []
    params = normalize_params(raw_params)
    raw_tools = data.get("tools")
    if isinstance(raw_tools, str):
        try:
            raw_tools = json.loads(raw_tools)
        except Exception:  # noqa: BLE001
            raw_tools = []
    tools = [str(t).strip() for t in (raw_tools or []) if str(t).strip()][:12]
    slug = str(data.get("slug") or allow_slug or "").strip().lower()
    if slug and not SLUG_RE.match(slug):
        if kind == "code":
            errors.append("slug 只能用小写字母、数字、下划线，且以字母开头（2-32 位）")
        slug = ""
    if not slug:
        slug = "sk" + uuid.uuid4().hex[:8]
    cleaned = {
        "name": name or "未命名技能",
        "slug": slug,
        "description": description,
        "kind": kind,
        "prompt": prompt,
        "code": code,
        "params": _dumps(params),
        "tools": _dumps(tools),
        "enabled": bool(data.get("enabled", True)),
    }
    return cleaned, errors


def skill_out(row: Skill) -> dict[str, Any]:
    params = normalize_params(_loads(row.params, []))
    kind = row.kind or "prompt"
    return {
        "id": row.id,
        "name": row.name,
        "slug": row.slug,
        "description": row.description,
        "kind": kind,
        "prompt": row.prompt,
        "code": row.code,
        "params": [p["name"] for p in params],
        "param_specs": params,
        "tools": _loads(row.tools, []),
        "tool": (SKILL_TOOL_PREFIX + row.slug) if kind == "code" else "",
        "enabled": bool(row.enabled),
        "source_session": row.source_session or "",
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


async def list_rows(db: AsyncSession) -> list[Skill]:
    stmt = select(Skill).order_by(Skill.updated_at.desc(), Skill.created_at.desc())
    return list((await db.execute(stmt)).scalars().all())


async def _unique_slug(db: AsyncSession, slug: str, *, exclude_id: str = "") -> str:
    base = slug or ("sk" + uuid.uuid4().hex[:8])
    candidate = base
    n = 2
    while True:
        stmt = select(Skill).where(Skill.slug == candidate)
        row = (await db.execute(stmt)).scalars().first()
        if row is None or row.id == exclude_id:
            return candidate
        candidate = f"{base[:28]}_{n}"
        n += 1


async def create_skill_row(
    db: AsyncSession, data: dict[str, Any], *, source_session: str = "", auto_slug: bool = True
) -> Skill:
    """校验并写入一条技能记录（flush，不 commit；由调用方统一提交）。校验失败抛 ValueError。"""
    cleaned, errors = clean_payload(data)
    if errors:
        raise ValueError("；".join(errors))
    if auto_slug:
        cleaned["slug"] = await _unique_slug(db, cleaned["slug"])
    row = Skill(**cleaned, source_session=source_session[:32])
    db.add(row)
    await db.flush()
    return row


# ---------------------------------------------------------------------------
# 代码技能执行
# ---------------------------------------------------------------------------


async def run_skill_code(code: str, args: dict[str, Any], timeout: float = 20.0) -> dict[str, Any]:
    """在隔离子进程里执行技能代码的 run(args)，返回 {ok, result, error, traceback, stdout, duration_ms}。"""
    blocked = scan_code_blocked(code)
    if blocked:
        return {"ok": False, "error": f"代码里有被禁止的写法：{blocked}"}
    errors = _check_code(code)
    if errors:
        return {"ok": False, "error": "；".join(errors)}
    exe = _python_exe()
    if not exe:
        return {"ok": False, "error": "找不到可用的 Python 解释器（打包版需在 PATH 里有 python）"}
    try:
        from app.core.workspace import load_roots

        root, _ = await load_roots()
        workdir = str(root)
    except Exception:  # noqa: BLE001
        workdir = os.getcwd()

    tmp_root = settings.data_dir / "tmp"
    tmp_root.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="agent_skill_", dir=str(tmp_root)))
    started = time.perf_counter()
    try:
        (tmp / "skill_main.py").write_text(code, encoding="utf-8")
        (tmp / "harness.py").write_text(_HARNESS, encoding="utf-8")
        env = {
            "PYTHONIOENCODING": "utf-8",
            "PYTHONUTF8": "1",
            "PATH": os.environ.get("PATH", ""),
            "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
            "TEMP": str(tmp),
            "TMP": str(tmp),
            "AGENT_WORKSPACE": workdir,
        }
        try:
            proc = await asyncio.create_subprocess_exec(
                exe,
                "-I",
                "-X",
                "utf8",
                str(tmp / "harness.py"),
                cwd=workdir,
                env=env,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except OSError as exc:
            return {"ok": False, "error": f"无法启动 Python：{exc}"}
        payload_in = json.dumps(args or {}, ensure_ascii=False, default=str).encode("utf-8")
        try:
            out_b, err_b = await asyncio.wait_for(proc.communicate(payload_in), timeout=timeout)
        except asyncio.TimeoutError:
            await _kill_tree(proc)
            return {"ok": False, "error": f"执行超时（>{timeout:g}s），已终止进程树", "duration_ms": int(timeout * 1000)}
        except asyncio.CancelledError:
            await _kill_tree(proc)
            raise
        duration_ms = int((time.perf_counter() - started) * 1000)
        out = (out_b or b"").decode("utf-8", "replace").strip()
        err = (err_b or b"").decode("utf-8", "replace").strip()
        parsed: dict[str, Any] | None = None
        for line in reversed(out.splitlines()):
            line = line.strip()
            if not (line.startswith("{") and line.endswith("}")):
                continue
            try:
                cand = json.loads(line)
            except Exception:  # noqa: BLE001
                continue
            if isinstance(cand, dict) and "ok" in cand:
                parsed = cand
                break
        if parsed is None:
            detail = (err or out or "技能没有输出结果").strip()
            return {
                "ok": False,
                "error": f"技能没有返回可解析的结果：{detail[-300:]}",
                "stdout": out[:2000],
                "stderr": err[:2000],
                "duration_ms": duration_ms,
            }
        return {
            "ok": bool(parsed.get("ok")),
            "result": parsed.get("result"),
            "error": str(parsed.get("error") or ""),
            "traceback": str(parsed.get("traceback") or ""),
            "stdout": out[:2000],
            "stderr": err[:2000],
            "duration_ms": duration_ms,
        }
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------------------
# 注册成 Agent 工具：skill_<slug>
# ---------------------------------------------------------------------------


def skill_tool_name(slug: str) -> str:
    return SKILL_TOOL_PREFIX + slug


def _tool_spec_for(row: Skill) -> ToolSpec:
    params = normalize_params(_loads(row.params, []))
    fields: dict[str, Any] = {}
    for p in params:
        fields[p["name"]] = (
            str,
            Field(default=p["default"], description=p["desc"] or p["name"]),
        )
    if not fields:
        fields["input"] = (str, Field(default="", description="可选的补充输入，一般留空"))
    args_model = create_model(f"SkillArgs_{row.slug}", **fields)
    skill_name = row.name
    code = row.code

    async def handler(args: BaseModel) -> str:
        res = await run_skill_code(code, args.model_dump())
        if res.get("ok"):
            return ok(
                f"技能「{skill_name}」执行成功（{res.get('duration_ms', 0)}ms）",
                {"result": res.get("result"), "stdout": res.get("stdout", "")[:3000]},
            )
        return fail(
            f"技能「{skill_name}」执行失败：{res.get('error') or '未知错误'}",
            code="skill_error",
            data={"traceback": (res.get("traceback") or "")[:1500], "stderr": (res.get("stderr") or "")[:1000]},
        )

    param_note = "；".join(f"{p['name']}：{p['desc'] or p['name']}" + (f"（默认 {p['default']}）" if p["default"] else "") for p in params)
    desc_lines = [
        f"自定义技能「{skill_name}」（本地 Python 函数，直接调用即可拿到计算结果）。{(row.description or '').strip()}",
    ]
    if param_note:
        desc_lines.append(f"参数：{param_note}。")
    desc_lines.append(
        "限制：在隔离子进程里运行，默认 20 秒超时；只能做计算、解析与文本处理，不要用它改工作区文件；"
        "失败时 ok=false 且 code=skill_error，按 error 调整参数重试或换方案。"
    )
    return ToolSpec(
        name=skill_tool_name(row.slug),
        display_name=f"技能 · {row.name}",
        description="\n".join(desc_lines),
        category="skill",
        args_model=args_model,
        handler=handler,
        default_enabled=True,
        danger=True,
    )


def _sig(row: Skill) -> tuple:
    return (row.name, row.description, row.code, row.params, row.enabled)


async def sync_skill_tools(db: AsyncSession) -> list[Skill]:
    """把数据库里的代码技能同步成运行时工具（新增/更新/移除），返回全部技能记录。"""
    rows = await list_rows(db)
    wanted: dict[str, Skill] = {}
    for row in rows:
        if row.kind == "code" and row.enabled and row.slug:
            wanted[skill_tool_name(row.slug)] = row
    for name in [n for n in list(_REGISTRY.keys()) if n.startswith(SKILL_TOOL_PREFIX)]:
        if name not in wanted:
            unregister(name)
            _SKILL_SIG.pop(name, None)
    for name, row in wanted.items():
        sig = _sig(row)
        if _REGISTRY.get(name) is not None and _SKILL_SIG.get(name) == sig:
            continue
        unregister(name)
        try:
            register(_tool_spec_for(row))
            _SKILL_SIG[name] = sig
        except Exception:  # noqa: BLE001 —— 单个技能注册失败不影响其它技能
            unregister(name)
            _SKILL_SIG.pop(name, None)
    return rows
