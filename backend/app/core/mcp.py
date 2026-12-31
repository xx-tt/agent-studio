"""MCP（Model Context Protocol）客户端：接入第三方 MCP server 的工具。

- server 配置与工具清单都存本机数据库（AppSetting 表，前缀 mcp.server. / mcp.tools.）；
- 连接采用「按需启动 + 常驻复用」：首次调用（或在设置页测试连接）时启动 server 子进程，
  会话保持常驻，后续调用复用；崩溃后标记 error，下次调用自动重启；
- 每个启用的 server 的工具缓存注册为 Agent 工具 `mcp_<server>_<tool>`，开关粒度到 server；
- 未标记「信任」的 server，其工具每次调用前都会弹批准卡片（高风险，不提供记住）。

协议实现基于官方 MCP Python SDK（mcp），仅支持 stdio 传输。
"""

from __future__ import annotations

import asyncio
import json
import re
import uuid
from typing import Any, Awaitable, Callable, Optional

from pydantic import BaseModel, Field, create_model
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.kv import kv_del, kv_items, kv_set
from app.tools.base import _REGISTRY, ToolSpec, register, unregister
from app.tools.result import fail, ok

SERVER_PREFIX = "mcp.server."
TOOLS_PREFIX = "mcp.tools."
MCP_TOOL_PREFIX = "mcp_"

CALL_TIMEOUT = 120.0  # 单次工具调用超时
START_TIMEOUT = 20.0  # 等待 server 握手完成的超时
MAX_OUTPUT_CHARS = 8000

# 工具注册指纹：指纹不变就不重复注册（避免每次会话都重建 args model）
_MCP_SIG: dict[str, tuple] = {}


def _loads(raw: Any, default: Any) -> Any:
    if isinstance(raw, (list, dict)):
        return raw
    try:
        val = json.loads(raw or "null")
        return val if val is not None else default
    except Exception:  # noqa: BLE001
        return default


def _slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9_]+", "_", (name or "").lower()).strip("_")
    if not slug:
        # 纯中文等无法转写的名称：生成带随机后缀的 slug，避免多台 server 挤到同一个标识
        slug = f"srv{uuid.uuid4().hex[:4]}"
    return slug[:24]


# ---------------------------------------------------------------------------
# 连接管理：actor 模式，会话任务独占 AsyncExitStack，请求经队列串行执行
# ---------------------------------------------------------------------------


class MCPConnection:
    """一个 MCP server 的常驻连接。stdio_client 必须在同一任务里进出，
    所以由会话任务持有上下文，其他调用方通过队列投递请求。"""

    def __init__(self, cfg: dict[str, Any]):
        self.cfg = cfg
        self.status = "starting"  # starting / running / stopped / error
        self.error = ""
        self._q: asyncio.Queue = asyncio.Queue()
        self._task: asyncio.Task | None = None

    def start(self) -> None:
        if self._task is None or self._task.done():
            self.status = "starting"
            self.error = ""
            self._task = asyncio.create_task(self._run())

    async def _run(self) -> None:
        try:
            from mcp import ClientSession, StdioServerParameters
            from mcp.client.stdio import get_default_environment, stdio_client

            env = {**get_default_environment(), **(self.cfg.get("env") or {})}
            params = StdioServerParameters(
                command=self.cfg["command"],
                args=[str(a) for a in (self.cfg.get("args") or [])],
                env=env,
                cwd=(self.cfg.get("cwd") or "").strip() or None,
            )
            async with stdio_client(params) as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    self.status = "running"
                    self.error = ""
                    while True:
                        item = await self._q.get()
                        if item is None:
                            self.status = "stopped"
                            return
                        fn, fut = item
                        try:
                            if not fut.done():
                                fut.set_result(await fn(session))
                        except asyncio.CancelledError:
                            raise
                        except BaseException as exc:  # noqa: BLE001
                            if not fut.done():
                                fut.set_exception(exc)
        except asyncio.CancelledError:
            self.status = "stopped"
            raise
        except BaseException as exc:  # noqa: BLE001 —— 进程崩溃 / 握手失败
            self.status = "error"
            self.error = f"{type(exc).__name__}: {exc}"[:400]
            self._fail_pending()

    def _fail_pending(self) -> None:
        while not self._q.empty():
            item = self._q.get_nowait()
            if item is None:
                continue
            _, fut = item
            if not fut.done():
                fut.set_exception(RuntimeError(self.error or "MCP server 连接已断开"))

    async def wait_ready(self, timeout: float = START_TIMEOUT) -> None:
        deadline = asyncio.get_event_loop().time() + timeout
        while self.status == "starting":
            if asyncio.get_event_loop().time() >= deadline:
                raise TimeoutError(f"等待 MCP server「{self.cfg.get('name')}」握手超时（{timeout:g}s）")
            await asyncio.sleep(0.05)
        if self.status == "error":
            raise RuntimeError(f"MCP server 启动失败：{self.error}")

    async def call(self, fn: Callable[[Any], Awaitable[Any]], timeout: float = CALL_TIMEOUT) -> Any:
        """在会话任务里执行 fn(session)，串行排队执行。"""
        if self._task is None or self._task.done():
            raise RuntimeError("MCP server 会话已结束")
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        await self._q.put((fn, fut))
        return await asyncio.wait_for(fut, timeout=timeout)

    async def stop(self) -> None:
        if self._task is None or self._task.done():
            return
        self._q.put_nowait(None)
        try:
            await asyncio.wait_for(asyncio.shield(self._task), timeout=5.0)
        except Exception:  # noqa: BLE001 —— 退出卡住就强杀任务（取消会触发上下文清理）
            self._task.cancel()
            try:
                await self._task
            except Exception:  # noqa: BLE001
                pass


_CONNECTIONS: dict[str, MCPConnection] = {}


def _conn_for(cfg: dict[str, Any]) -> MCPConnection:
    conn = _CONNECTIONS.get(cfg["id"])
    if conn is None:
        conn = MCPConnection(cfg)
        _CONNECTIONS[cfg["id"]] = conn
        conn.start()
    elif conn.status in ("error", "stopped") and (conn._task is None or conn._task.done()):
        conn.start()
    return conn


def connection_status(server_id: str) -> str:
    conn = _CONNECTIONS.get(server_id)
    return conn.status if conn else "stopped"


async def stop_connection(server_id: str) -> None:
    conn = _CONNECTIONS.pop(server_id, None)
    if conn is not None:
        await conn.stop()


async def shutdown_all() -> None:
    for server_id in list(_CONNECTIONS.keys()):
        await stop_connection(server_id)


async def _ensure_session(cfg: dict[str, Any]) -> MCPConnection:
    conn = _conn_for(cfg)
    await conn.wait_ready()
    return conn


# ---------------------------------------------------------------------------
# server 配置 CRUD（存 KV）
# ---------------------------------------------------------------------------


def _clean_server(data: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    errors: list[str] = []
    name = str(data.get("name") or "").strip()[:40]
    if not name:
        errors.append("缺少 server 名称 name")
    command = str(data.get("command") or "").strip()
    if not command:
        errors.append("缺少启动命令 command（例如 npx、uvx、python）")
    raw_args = data.get("args")
    if isinstance(raw_args, str):
        args = [a.strip() for a in raw_args.replace("\r", "").split("\n") if a.strip()]
    elif isinstance(raw_args, list):
        args = [str(a).strip() for a in raw_args if str(a).strip()]
    else:
        args = []
    raw_env = data.get("env")
    env: dict[str, str] = {}
    if isinstance(raw_env, str):
        for line in raw_env.replace("\r", "").split("\n"):
            line = line.strip()
            if not line or "=" not in line:
                continue
            k, _, v = line.partition("=")
            env[k.strip()] = v.strip()
    elif isinstance(raw_env, dict):
        env = {str(k).strip(): str(v) for k, v in raw_env.items() if str(k).strip()}
    cwd = str(data.get("cwd") or "").strip()
    sid = str(data.get("id") or "").strip() or uuid.uuid4().hex[:10]
    cleaned = {
        "id": sid,
        "name": name,
        "slug": str(data.get("slug") or "").strip() or _slugify(name),
        "command": command,
        "args": args,
        "env": env,
        "cwd": cwd,
        "enabled": bool(data.get("enabled", True)),
        "trusted": bool(data.get("trusted", False)),
    }
    return cleaned, errors


async def load_servers(db: AsyncSession) -> list[dict[str, Any]]:
    raw = await kv_items(db, SERVER_PREFIX)
    out = [_loads(v, {}) for v in raw.values()]
    return [s for s in out if s.get("id")]


async def _save_server(db: AsyncSession, cfg: dict[str, Any]) -> None:
    await kv_set(db, SERVER_PREFIX + cfg["id"], json.dumps(cfg, ensure_ascii=False))


async def create_server(db: AsyncSession, data: dict[str, Any]) -> dict[str, Any]:
    cfg, errors = _clean_server(data)
    if errors:
        raise ValueError("；".join(errors))
    servers = await load_servers(db)
    if any(s["slug"] == cfg["slug"] for s in servers):
        raise ValueError("已存在同名标识的 server（名称转小写后重复），请换个名称")
    await _save_server(db, cfg)
    return cfg


async def update_server(db: AsyncSession, server_id: str, data: dict[str, Any]) -> dict[str, Any]:
    servers = await load_servers(db)
    old = next((s for s in servers if s["id"] == server_id), None)
    if old is None:
        raise ValueError("server 不存在")
    merged = {**old, **data}
    cfg, errors = _clean_server(merged)
    if errors:
        raise ValueError("；".join(errors))
    cfg["id"] = server_id
    if any(s["slug"] == cfg["slug"] and s["id"] != server_id for s in servers):
        raise ValueError("已存在同名标识的 server，请换个名称")
    await _save_server(db, cfg)
    structural = any(old.get(f) != cfg.get(f) for f in ("command", "args", "env", "cwd"))
    if structural:
        # 命令 / 参数 / 环境变了：旧会话与工具缓存不再可信，停掉并要求重新测试
        await stop_connection(server_id)
        await kv_set(db, TOOLS_PREFIX + server_id, "[]")
    return cfg


async def set_server_flags(db: AsyncSession, server_id: str, *, enabled: bool | None = None, trusted: bool | None = None) -> dict[str, Any]:
    servers = await load_servers(db)
    cfg = next((s for s in servers if s["id"] == server_id), None)
    if cfg is None:
        raise ValueError("server 不存在")
    if enabled is not None:
        cfg["enabled"] = bool(enabled)
    if trusted is not None:
        cfg["trusted"] = bool(trusted)
    await _save_server(db, cfg)
    if cfg["enabled"] is False:
        await stop_connection(server_id)
    return cfg


async def delete_server(db: AsyncSession, server_id: str) -> None:
    await stop_connection(server_id)
    servers = await load_servers(db)
    for s in servers:
        if s["id"] == server_id:
            await kv_del(db, SERVER_PREFIX + server_id)
    await kv_del(db, TOOLS_PREFIX + server_id)


async def cache_tools(db: AsyncSession, server_id: str, tools: list[dict[str, Any]]) -> None:
    await kv_set(db, TOOLS_PREFIX + server_id, json.dumps(tools, ensure_ascii=False))


# ---------------------------------------------------------------------------
# 连接测试：启动 → 握手 → 列工具 → 缓存清单（会话保持常驻供后续调用复用）
# ---------------------------------------------------------------------------


def _tool_cache_item(t: Any) -> dict[str, Any]:
    schema: dict[str, Any] = {}
    try:
        schema = getattr(t, "inputSchema", None) or {}
        if not isinstance(schema, dict):
            schema = {}
    except Exception:  # noqa: BLE001
        schema = {}
    return {
        "name": t.name,
        "description": (t.description or "").strip(),
        "schema": schema,
    }


async def test_server(db: AsyncSession, cfg: dict[str, Any]) -> dict[str, Any]:
    conn = _conn_for(cfg)
    try:
        await conn.wait_ready()
        tools = await conn.call(lambda s: s.list_tools(), timeout=START_TIMEOUT)
    except Exception as exc:  # noqa: BLE001
        await stop_connection(cfg["id"])
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:400], "tools": []}
    items = [_tool_cache_item(t) for t in tools.tools]
    await cache_tools(db, cfg["id"], items)
    return {"ok": True, "tools": items, "error": ""}


# ---------------------------------------------------------------------------
# 注册为 Agent 工具：mcp_<server>_<tool>
# ---------------------------------------------------------------------------


def _args_model(tool_name: str, schema: dict[str, Any], *, wrap: list[bool]) -> type[BaseModel]:
    """从 MCP 工具的 JSON schema 构建 pydantic 参数模型；字段名不合法时退化为单个 dict。"""
    props = schema.get("properties") if isinstance(schema, dict) else None
    required = set(schema.get("required") or []) if isinstance(schema, dict) else set()
    type_map = {
        "string": str,
        "integer": int,
        "number": float,
        "boolean": bool,
        "array": list,
        "object": dict,
    }
    fields: dict[str, Any] = {}
    valid = isinstance(props, dict) and bool(props)
    if valid:
        for key, spec in props.items():
            spec = spec if isinstance(spec, dict) else {}
            if not key.isidentifier() or key.startswith("_"):
                valid = False
                break
            ann = type_map.get(spec.get("type"), Any)
            desc = str(spec.get("description") or key)[:300]
            if key in required:
                fields[key] = (ann, Field(description=desc))
            else:
                fields[key] = (Optional[ann], Field(default=None, description=desc))
    if not valid:
        wrap[0] = True
        return create_model(
            f"MCPArgs_{tool_name}",
            arguments=(dict, Field(default={}, description="工具参数对象，键值对形式，按该工具的入参说明填写")),
        )
    wrap[0] = False
    if not fields:
        fields["value"] = (str, Field(default="", description="可选的补充输入，一般留空"))
    return create_model(f"MCPArgs_{tool_name}", **fields)


def _format_call_result(result: Any) -> tuple[bool, str]:
    """把 MCP CallToolResult 转成 (is_error, text)。"""
    parts: list[str] = []
    try:
        for item in (result.content or []):
            kind = type(item).__name__
            text = getattr(item, "text", None)
            if isinstance(text, str) and text:
                parts.append(text)
                continue
            mime = getattr(item, "mimeType", "") or ""
            uri = getattr(item, "uri", "") or ""
            url = getattr(item, "url", "") or ""
            if kind == "ImageContent" or mime.startswith("image/"):
                parts.append(f"[图片内容 mime={mime or 'unknown'} {url or uri or ''}]".strip())
            elif kind == "AudioContent" or mime.startswith("audio/"):
                parts.append(f"[音频内容 mime={mime or 'unknown'}]")
            elif kind == "EmbeddedResource" or uri:
                parts.append(f"[内嵌资源 uri={uri}]")
            else:
                parts.append(f"[{kind} 内容，无法直接展示]")
    except Exception as exc:  # noqa: BLE001
        return True, f"解析 MCP 返回内容失败：{type(exc).__name__}: {exc}"
    text = "\n".join(p for p in parts if p).strip()
    truncated = len(text) > MAX_OUTPUT_CHARS
    if truncated:
        text = text[:MAX_OUTPUT_CHARS] + "\n…（输出超长已截断）"
    is_error = bool(getattr(result, "isError", False))
    return is_error, text or "（工具没有返回内容）"


def _spec_for(server: dict[str, Any], tool: dict[str, Any], tool_key: str) -> ToolSpec:
    server_name = server.get("name") or server["id"]
    server_slug = server.get("slug") or _slugify(server_name)
    trusted = bool(server.get("trusted"))
    mcp_name = tool["name"]
    tool_desc = (tool.get("description") or "").strip()
    wrap: list[bool] = [False]
    args_model = _args_model(tool_key.replace("-", "_"), tool.get("schema") or {}, wrap=wrap)
    display = f"MCP · {server_name} · {mcp_name}"

    approval_note = (
        "该 server 已被标记为信任，调用不再弹批准卡片。" if trusted else "每次调用前会先弹批准卡片（高风险，不提供记住）。"
    )
    limits = (
        f"限制：由 MCP server「{server_name}」提供的第三方工具，能力以它的描述为准；{approval_note}"
        f"单次调用超时 {CALL_TIMEOUT:g} 秒。失败：code=approval_required（非交互会话且需批准）、"
        "approval_denied（用户拒绝）、mcp_unavailable（server 启动失败或连接断开，可重试）、"
        "mcp_timeout（调用超时，可减小参数规模重试）、mcp_error（工具返回 isError，按内容调整参数）。"
    )

    async def handler(args: BaseModel) -> str:
        from app.core.context import current_ctx

        data = args.model_dump(exclude_none=True)
        payload = data.get("arguments") if wrap[0] else data
        if not isinstance(payload, dict):
            payload = {}

        ctx = current_ctx()
        if not trusted:
            preview = json.dumps(payload, ensure_ascii=False)[:300]
            if ctx is None:
                return fail(
                    f"调用 MCP 工具 {mcp_name} 需要用户确认；当前不是交互式会话，无法请求批准",
                    code="approval_required",
                    data={"tool": tool_key, "server": server_name},
                )
            dec = await ctx.ask(
                kind="mcp",
                title=f"调用 MCP 工具 {mcp_name}",
                summary=f"第三方 server「{server_name}」提供的工具，尚未标记信任，先确认再执行",
                payload={"tool": tool_key, "server": server_name, "note": approval_note},
                permission=f"MCP 工具（{server_name}）",
                method=f"{mcp_name}({preview})",
                next_step="执行该工具并把返回内容交给模型继续处理",
                how=f"{mcp_name} {preview}",
                risk="high",
            )
            if dec.get("decision") != "approve":
                return fail("未执行：用户拒绝调用该 MCP 工具", code="approval_denied", data={"tool": tool_key})

        last_err = ""
        for attempt in range(2):  # 连接失效（server 崩溃/被改配置）时重启重试一次
            try:
                conn = await _ensure_session(server)
                result = await conn.call(lambda s: s.call_tool(mcp_name, arguments=payload), timeout=CALL_TIMEOUT)
                is_error, text = _format_call_result(result)
                if is_error:
                    return fail(
                        f"MCP 工具 {mcp_name} 返回错误：{text[:600]}",
                        code="mcp_error",
                        data={"tool": tool_key, "content": text},
                        truncated=len(text) > MAX_OUTPUT_CHARS,
                    )
                return ok(
                    f"MCP 工具 {mcp_name} 执行成功（server：{server_name}）",
                    {"content": text, "server": server_name, "tool": tool_key},
                    truncated=len(text) >= MAX_OUTPUT_CHARS,
                )
            except asyncio.TimeoutError:
                return fail(
                    f"MCP 工具 {mcp_name} 调用超时（>{CALL_TIMEOUT:g}s）",
                    code="mcp_timeout",
                    data={"tool": tool_key},
                )
            except Exception as exc:  # noqa: BLE001
                last_err = f"{type(exc).__name__}: {exc}"[:300]
                await stop_connection(server["id"])
        return fail(
            f"MCP 工具 {mcp_name} 无法执行：{last_err}",
            code="mcp_unavailable",
            data={"tool": tool_key, "server": server_name},
        )

    return ToolSpec(
        name=tool_key,
        display_name=display,
        description=f"第三方 MCP 工具（来自 server「{server_name}」）。{tool_desc}".strip(),
        category="mcp",
        args_model=args_model,
        handler=handler,
        default_enabled=True,
        danger=True,
        confirm=not trusted,
    )


def _tool_key(server: dict[str, Any], mcp_name: str) -> str:
    slug = server.get("slug") or _slugify(server.get("name") or "")
    tail = re.sub(r"[^a-z0-9_]+", "_", mcp_name.lower()).strip("_") or "tool"
    return f"{MCP_TOOL_PREFIX}{slug}_{tail}"[:64]


def _sig(server: dict[str, Any], tool: dict[str, Any]) -> tuple:
    return (
        server["id"],
        server.get("name"),
        bool(server.get("trusted")),
        server.get("command"),
        json.dumps(server.get("args") or [], ensure_ascii=False),
        json.dumps(server.get("env") or {}, ensure_ascii=False, sort_keys=True),
        tool["name"],
        tool.get("description"),
        json.dumps(tool.get("schema") or {}, ensure_ascii=False, sort_keys=True),
    )


async def sync_mcp_tools(db: AsyncSession) -> None:
    """把已启用 server 的缓存工具清单同步成运行时工具（与技能库同一套指纹机制）。"""
    servers = await load_servers(db)
    cached = await kv_items(db, TOOLS_PREFIX)
    wanted: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}
    for server in servers:
        if not server.get("enabled"):
            continue
        for tool in _loads(cached.get(server["id"], ""), []):
            if not isinstance(tool, dict) or not tool.get("name"):
                continue
            wanted[_tool_key(server, tool["name"])] = (server, tool)
    for name in [n for n in list(_REGISTRY.keys()) if n.startswith(MCP_TOOL_PREFIX)]:
        if name not in wanted:
            unregister(name)
            _MCP_SIG.pop(name, None)
    for name, (server, tool) in wanted.items():
        sig = _sig(server, tool)
        if _REGISTRY.get(name) is not None and _MCP_SIG.get(name) == sig:
            continue
        unregister(name)
        try:
            register(_spec_for(server, tool, name))
            _MCP_SIG[name] = sig
        except Exception:  # noqa: BLE001 —— 单个工具注册失败不影响其它
            unregister(name)
            _MCP_SIG.pop(name, None)
