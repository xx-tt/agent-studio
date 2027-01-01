from __future__ import annotations

import asyncio
import json
import time
from datetime import datetime, timezone
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage, SystemMessage
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.react import AgentRun, build_agent_graph, system_prompt
from app.api.sessions import message_out
from app.api.tools import enabled_tool_names
from app.core import governance, kb, selector, session_state
from app.core.config import settings
from app.core.context import CURRENT_CTX, RunContext
from app.core.security import decrypt_secret
from app.core.workspace import load_workspace_config
from app.db.models import ChatSession, ChatSummary, Message, ModelConfig
from app.db.session import SessionLocal, get_db
from app.llm.gateway import ChatTarget, build_chat_model, to_lc_messages
from app.tools.result import parse_result, summarize_output

router = APIRouter(prefix="/sessions", tags=["chat"])

HISTORY_LIMIT = 60  # 历史消息硬上限（仅异常兜底；正常压缩后只保留最近 keep 条）
RECENT_KEEP = 10  # 最近 N 条消息永不压缩
RECENT_KEEP_SAVER = 6
MANUAL_KEEP = 4  # 手动「立即压缩」保留的最近消息数
PENDING_COUNT_FALLBACK = 16  # 兜底：可压缩的旧消息达到这么多条时也触发摘要
HISTORY_SOFT_CAP = 12_000  # 历史（摘要 + 近期对话）token 预算：超过就压缩，和窗口大小无关
HISTORY_SOFT_CAP_SAVER = 6_000
TRANSCRIPT_MSG_CHARS = 1_200  # 生成摘要时每条消息最多带入的字数
TRANSCRIPT_CHUNK_CHARS = 14_000  # 摘要输入分块大小（超过就分多次合并）
MAX_SUMMARY_CALLS = 6  # 单次压缩最多调用几次模型
SUMMARY_MAX_CHARS = 1_600  # 摘要硬上限字数
RECURSION_LIMIT = 120  # 每次工具调用占 2 步（agent + tools），120 约允许 60 次工具调用
MAX_OUTPUT_CHARS = 12000
SAVER_RECENT_KEEP = RECENT_KEEP_SAVER
SAVER_HISTORY_LIMIT = 30
HISTORY_LIMIT_SAVER = SAVER_HISTORY_LIMIT
COMPRESS_TRIGGER_CHARS = 6000  # 兼容旧常量（已不使用）

# 这些工具的调用不写入工作记忆步骤（读类/元工具，避免刷屏）
SKIP_STEP_TOOLS = {
    "fs_list", "fs_read", "fs_search", "recall", "task_memory", "plan_task", "update_plan", "load_skill",
}

# 正在生成的会话 → 运行上下文（含取消信号、待确认审批与慢步骤等待）
_ACTIVE: dict[str, RunContext] = {}


class ChatAttachment(BaseModel):
    path: str = Field(min_length=1, max_length=500)
    name: str = ""
    size: int = 0


class ChatIn(BaseModel):
    content: str
    attachments: list[ChatAttachment] = Field(default_factory=list)  # 独立附加文件，不污染用户消息正文
    force_budget: bool = False  # 预算已用尽时用户确认「继续本次」后为 True
    skills: list[str] = Field(default_factory=list)  # 输入框主动选择的技能（slug 或名称）
    tools: list[str] = Field(default_factory=list)  # 输入框主动选择的工具（工具名）
    quick: list[str] = Field(default_factory=list)  # 快捷控制：kb / web / saver


class SlowIn(BaseModel):
    call_id: str = ""
    action: Literal["continue", "skip", "abort"] = "continue"


async def _attachment_context(attachments: list[ChatAttachment] | None) -> tuple[str, list[dict]]:
    """把附加文件转成后台系统上下文与展示清单，不拼进用户消息正文。

    图片附件（例如输入框「截屏」生成的 PNG）会先用视觉模型转成文字描述再交给主模型；
    没有配置视觉模型时只给出提示，不阻塞对话。
    """
    items: list[dict] = []
    seen: set[str] = set()
    for a in attachments or []:
        path = (a.path or "").strip()
        if not path or path in seen:
            continue
        seen.add(path)
        items.append({
            "path": path,
            "name": (a.name or path.replace("\\", "/").split("/")[-1])[:180],
            "size": int(a.size or 0),
        })
    if not items:
        return "", []
    lines = "\n".join(f"- {x['path']}" for x in items[:20])
    image_notes: list[str] = []
    try:
        from app.core.vision import IMAGE_EXTS, describe_image
        from app.core.workspace import load_roots, resolve_in_roots
    except Exception:  # noqa: BLE001
        IMAGE_EXTS, describe_image, load_roots, resolve_in_roots = (), None, None, None  # type: ignore[assignment]
    def _looks_image(x: dict) -> bool:
        for s in (str(x.get("name", "")), str(x.get("path", ""))):
            low = s.lower()
            if any(low.endswith(ext) for ext in IMAGE_EXTS):
                return True
        return False

    image_items = [x for x in items[:8] if _looks_image(x)] if IMAGE_EXTS else []
    if image_items and describe_image is not None:
        try:
            _, roots = await load_roots()
        except Exception:  # noqa: BLE001
            roots = []
        for x in image_items:
            x["image"] = True
            try:
                target = resolve_in_roots(x["path"], roots, must_exist=True)
            except Exception:  # noqa: BLE001
                image_notes.append(f"- {x['path']}（图片，未能定位文件，无法读取画面）")
                continue
            desc = await describe_image(target)
            if desc.get("available"):
                x["vision"] = True
                image_notes.append(f"- {x['path']}（图片，视觉模型描述：{desc['description']}）")
            else:
                image_notes.append(
                    f"- {x['path']}（图片，未能识别画面内容：{desc.get('reason') or '视觉模型不可用'}。"
                    "请如实告诉用户图片没能看清，并提示可在「设置 → 添加模型」添加视觉模型后再发图片）"
                )
    text = f"【本轮用户附加的文件，已写入工作区；请先按需读取并据此处理】\n{lines}"
    if image_notes:
        text += "\n图片附件的画面内容：\n" + "\n".join(image_notes)
    return text, items


def _sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False, default=str)}\n\n"


def _friendly_error(exc: Exception) -> str:
    """把框架英文异常转成用户能看懂的中文提示。"""
    text = str(exc)
    if "Recursion limit" in text or type(exc).__name__ == "GraphRecursionError":
        return "本轮连续调用工具已达步数上限，已自动停止以避免无限循环。可以基于已有结果继续提问，或把任务拆成几步分别完成。"
    return f"模型调用失败：{text}"


def _chunk_text(chunk) -> str:
    content = getattr(chunk, "content", "")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for part in content:
            if isinstance(part, str):
                parts.append(part)
            elif isinstance(part, dict) and part.get("type") == "text":
                parts.append(str(part.get("text", "")))
        return "".join(parts)
    return ""


def _to_text(content) -> str:
    if isinstance(content, str):
        return content
    try:
        return json.dumps(content, ensure_ascii=False)
    except Exception:  # noqa: BLE001
        return str(content)


def _lc_text(m) -> str:
    return _to_text(getattr(m, "content", ""))


def _add_usage(run: AgentRun, usage_meta) -> None:
    """累加模型返回的 token 用量（一次多轮工具调用会各有一份）。

    - prompt_tokens / completion_tokens：本回合所有模型调用的累加（费用口径，不变）；
    - last_prompt_tokens：最近一次模型调用的输入 token 数（上下文口径，用于校准「已用」）；
    - model_calls：本回合模型调用次数。
    """
    if not isinstance(usage_meta, dict):
        return
    inp = usage_meta.get("input_tokens")
    out = usage_meta.get("output_tokens")
    if inp is None and out is None:
        return
    cur = run.usage or {"prompt_tokens": 0, "completion_tokens": 0, "last_prompt_tokens": 0, "model_calls": 0}
    cur["prompt_tokens"] += int(inp or 0)
    cur["completion_tokens"] += int(out or 0)
    cur["last_prompt_tokens"] = int(inp or 0)
    cur["model_calls"] = int(cur.get("model_calls") or 0) + 1
    run.usage = cur


async def _resolve_target(db: AsyncSession) -> ChatTarget | None:
    cfg = (
        await db.execute(
            select(ModelConfig)
            .where(ModelConfig.kind == "chat")
            .order_by(ModelConfig.is_default.desc(), ModelConfig.id.asc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if cfg is not None:
        return ChatTarget(
            base_url=cfg.base_url,
            api_key=decrypt_secret(cfg.api_key_enc),
            model=cfg.model,
        )
    if settings.llm_api_key:
        return ChatTarget(
            base_url=settings.llm_base_url,
            api_key=settings.llm_api_key,
            model=settings.llm_model,
        )
    return None


# ---------------------------------------------------------------------------
# 历史消息、压缩与快照
# ---------------------------------------------------------------------------


async def _load_conv(db: AsyncSession, session_id: str) -> list[Message]:
    rows = (
        await db.execute(
            select(Message).where(Message.session_id == session_id).order_by(Message.id.asc())
        )
    ).scalars().all()
    return [m for m in rows if m.role in ("user", "assistant") and (m.content or "").strip()]


def _ts(value) -> float | None:
    """把 datetime / ISO 字符串统一成时间戳（用于比较「压缩是否比最后一次回复更新」）。"""
    if value is None:
        return None
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except Exception:  # noqa: BLE001
            return None
    if not isinstance(value, datetime):
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.timestamp()


def _history_breakdown(conv: list[Message], summary_row: ChatSummary | None) -> tuple[list[Message], str, int, int]:
    """返回 (未摘要的近期消息, 摘要文本, 摘要 token, 近期消息 token)。"""
    upto = summary_row.upto_id if summary_row else 0
    summary_text = (summary_row.text if summary_row else "") or ""
    kept = [m for m in conv if m.id > upto]
    return (
        kept,
        summary_text,
        governance.estimate_tokens(summary_text),
        sum(governance.estimate_tokens(m.content or "") for m in kept),
    )


def _build_history_lc(kept: list[Message], summary_text: str, limit: int) -> list:
    """拼装发给模型的历史：早期摘要 + 近期消息。

    安全阀：正常压缩后 kept 只剩最近 keep 条，不会触发截断；只有摘要生成连续失败等异常才会
    len(kept) > limit，此时只发最近 limit 条，并明确告诉模型有更早消息未发送（不静默丢弃）。
    """
    dropped = 0
    if limit > 0 and len(kept) > limit:
        dropped = len(kept) - limit
        kept = kept[-limit:]
    lc: list = []
    if summary_text:
        lc.append(
            SystemMessage(content=f"【早期对话摘要（更早的消息已压缩，供你延续上下文）】\n{summary_text}")
        )
    if dropped:
        lc.append(
            SystemMessage(
                content=f"【提示】因上下文窗口限制，较早的 {dropped} 条消息未发送；如需其中信息请向用户确认，不要臆测。"
            )
        )
    lc += to_lc_messages([(m.role, m.content) for m in kept])
    return lc


# ---------------------------------------------------------------------------
# 阶段摘要（早期对话 → 结构化摘要）
# ---------------------------------------------------------------------------


def _tool_line(name: str, args: Any, out: Any, is_error: bool) -> str:
    try:
        args_txt = json.dumps(args or {}, ensure_ascii=False, default=str)
    except Exception:  # noqa: BLE001
        args_txt = "{}"
    if len(args_txt) > 180:
        args_txt = args_txt[:180] + "…"
    if isinstance(out, str) and out.strip():
        try:
            res = summarize_output(out, limit=180).replace("\n", " ").strip()
        except Exception:  # noqa: BLE001
            res = out.replace("\n", " ")[:180]
    else:
        res = "（无输出）"
    return f"· 工具 {name}({args_txt}) → {'失败' if is_error else '成功'}：{res}"


def _transcript_entries(messages: list[Message]) -> list[str]:
    """把待压缩消息转写成摘要模型能读的对话稿；助手消息带工具调用记录（名称/参数/结果摘要）。"""
    entries: list[str] = []
    for m in messages:
        text = (m.content or "").strip()
        if m.role == "user":
            entries.append(f"用户：{text[:TRANSCRIPT_MSG_CHARS]}")
            continue
        meta: dict = {}
        try:
            loaded = json.loads(m.meta or "{}")
            if isinstance(loaded, dict):
                meta = loaded
        except Exception:  # noqa: BLE001
            meta = {}
        lines = [f"助手：{text[:TRANSCRIPT_MSG_CHARS] if text else '（无正文）'}"]
        for c in meta.get("tool_calls") or []:
            if isinstance(c, dict):
                lines.append(
                    _tool_line(str(c.get("name") or "工具"), c.get("args"), c.get("output"), bool(c.get("error")))
                )
        entries.append("\n".join(lines))
    return entries


def _summary_prompt(old_summary: str, transcript: str) -> str:
    return (
        "你负责压缩对话历史，生成一份供后续对话继续使用的阶段摘要。"
        "把「已有旧摘要」和「需要合并的新对话」合并为一份更新后的摘要。\n"
        "要求：\n"
        "1. 只保留对后续任务有用的信息；不编造未出现的事实，不写寒暄与客套话。\n"
        "2. 以下内容必须原样保留：用户目标与约束/偏好、关键数字与结论、已做出的决定、"
        "文件与产物路径、命令、未解决的问题与下一步。\n"
        "3. 对话中的「· 工具 名称(参数) → 结果」是工具调用记录：把关键结果写进对应小节，不要编造结果。\n"
        "4. 用中文按以下小节输出，某节没有内容写「无」；总长不超过 1200 字：\n"
        "【目标与约束】\n【已完成与结论】\n【文件与产物】\n【未完成与下一步】\n【工具调用要点】\n\n"
        f"【已有旧摘要】\n{old_summary or '无'}\n\n"
        f"【需要合并的新对话】\n{transcript}"
    )


async def _summarize_pending(
    target: ChatTarget, old_summary: str, pending: list[Message]
) -> tuple[str, int]:
    """把一批早期消息合并进摘要，返回 (新摘要, 最后一条被覆盖消息的 id)。

    - 按 TRANSCRIPT_CHUNK_CHARS 分块逐块合并（每块都把「当前摘要 + 本块对话」交给模型）；
    - 最多 MAX_SUMMARY_CALLS 块，超出部分本轮不压（upto_id 只推进到最后一条被覆盖的消息）；
    - 任一块失败或返回空 → 抛异常，由调用方保持原状（不推进 upto_id）。
    """
    entries = _transcript_entries(pending)
    chunks: list[list[tuple[Message, str]]] = []
    cur: list[tuple[Message, str]] = []
    size = 0
    for m, ent in zip(pending, entries):
        if cur and size + len(ent) > TRANSCRIPT_CHUNK_CHARS:
            chunks.append(cur)
            cur = []
            size = 0
        cur.append((m, ent))
        size += len(ent) + 2
    if cur:
        chunks.append(cur)
    if len(chunks) > MAX_SUMMARY_CALLS:
        chunks = chunks[:MAX_SUMMARY_CALLS]
    if not chunks:
        return "", 0
    model = build_chat_model(target, temperature=0.2)
    summary = old_summary or ""
    last_id = 0
    for chunk in chunks:
        transcript = "\n\n".join(e for _, e in chunk)
        res = await model.ainvoke([HumanMessage(content=_summary_prompt(summary, transcript))])
        text = _to_text(getattr(res, "content", "")).strip()
        if not text:
            raise ValueError("摘要模型返回空内容")
        summary = text[:SUMMARY_MAX_CHARS]
        last_id = chunk[-1][0].id
    return summary, last_id


async def _compact(
    db: AsyncSession,
    session_id: str,
    target: ChatTarget,
    *,
    keep_messages: int,
    summarize: bool,
    tool_min_chars: int = 800,
) -> list[dict]:
    """执行一次压缩，返回压缩事件列表。

    a) 最近 keep_messages 条之外的消息里的工具原始输出 → 原文存档、meta 换成摘要 + archive_id。
       只减小本地存储与界面卡片（历史消息发给模型时本来就不含工具输出），不改变模型上下文，
       因此不计入「节省的 token」；
    b) 早期对话轮次 → 合并成结构化阶段摘要（调用模型；超出单次上限时分块合并），被覆盖的消息
       不再进入模型提示；
    系统提示、最近 keep_messages 条消息、工作记忆（目标/步骤/产物/计划）永不压缩。
    """
    conv = await _load_conv(db, session_id)
    events: list[dict] = []
    cutoff = max(0, len(conv) - keep_messages)
    old_msgs = conv[:cutoff] if cutoff > 0 else []

    # a) 旧消息里的工具输出：归档 + 摘要替换（本地存储与界面用途，不影响模型上下文）
    archived: list[dict] = []
    t_before = t_after = 0
    touched = False
    for m in old_msgs:
        if m.role != "assistant":
            continue
        try:
            meta = json.loads(m.meta or "{}")
        except Exception:  # noqa: BLE001
            meta = {}
        if not isinstance(meta, dict):
            continue
        calls = meta.get("tool_calls") or []
        changed = False
        for c in calls:
            if not isinstance(c, dict) or c.get("compacted"):
                continue
            out = c.get("output")
            if not isinstance(out, str) or len(out) < tool_min_chars:
                continue
            env = parse_result(out)
            summary = summarize_output(out, limit=220)
            art = await governance.archive_tool_output(
                session_id,
                message_id=m.id,
                call_id=str(c.get("id") or ""),
                tool=str(c.get("name") or ""),
                label=f"{c.get('name') or '工具'} 输出（{len(out)} 字符）",
                content=out,
            )
            if not art:
                continue
            compacted_env: dict = {
                "ok": bool(env.get("ok", True)) if env else True,
                "summary": (summary + "（已压缩，原文已存档，可展开回看）")[:700],
                "data": {"compacted": True, "archive_id": art["id"], "chars": len(out)},
                "truncated": bool(env.get("truncated", False)) if env else False,
            }
            if env and env.get("ok") is False:
                compacted_env["error"] = compacted_env["summary"]
                compacted_env["code"] = env.get("code") or "error"
            new_out = json.dumps(compacted_env, ensure_ascii=False)
            c["output"] = new_out
            c["compacted"] = True
            c["archive_id"] = art["id"]
            tb = governance.estimate_tokens(out)
            ta = governance.estimate_tokens(new_out)
            t_before += tb
            t_after += ta
            archived.append({"id": art["id"], "label": art["label"], "tool": art.get("tool", ""), "chars": art.get("chars", 0)})
            changed = True
        if changed:
            m.meta = json.dumps(meta, ensure_ascii=False)
            touched = True
    if archived:
        if touched:
            await db.commit()
        ev = await governance.record_compaction(
            session_id,
            kind="tools",
            count=len(archived),
            tokens_before=t_before,
            tokens_after=t_after,
            summary=f"归档 {len(archived)} 条旧消息里的工具输出（原文已存本地，可回看；不影响模型上下文）",
            archives=archived,
        )
        events.append(ev)

    # b) 早期对话 → 结构化阶段摘要（调用模型；分块合并）
    if summarize and old_msgs:
        summary_row = await db.get(ChatSummary, session_id)
        upto = summary_row.upto_id if summary_row else 0
        old_summary = (summary_row.text if summary_row else "") or ""
        pending = [m for m in old_msgs if m.id > upto]
        if pending:
            new_summary = ""
            last_id = 0
            try:
                new_summary, last_id = await _summarize_pending(target, old_summary, pending)
            except Exception as exc:  # noqa: BLE001 摘要失败不阻塞对话
                import logging

                logging.getLogger(__name__).warning("阶段摘要生成失败，跳过本次对话压缩: %r", exc)
            if new_summary and last_id:
                if summary_row is None:
                    db.add(ChatSummary(session_id=session_id, upto_id=last_id, text=new_summary))
                else:
                    summary_row.upto_id = last_id
                    summary_row.text = new_summary
                    summary_row.updated_at = datetime.now(timezone.utc)
                await db.commit()
                included = [m for m in pending if m.id <= last_id]
                tb = governance.estimate_tokens(old_summary) + sum(
                    governance.estimate_tokens(m.content or "") for m in included
                )
                ta = governance.estimate_tokens(new_summary)
                ev = await governance.record_compaction(
                    session_id,
                    kind="turns",
                    count=len(included),
                    tokens_before=tb,
                    tokens_after=ta,
                    summary=new_summary[:400],
                    archives=[],
                )
                events.append(ev)
    return events


async def _prepare_history(
    db: AsyncSession,
    session_id: str,
    target: ChatTarget,
    *,
    system_text: str,
    kb_text: str,
    current_input: str,
    window: int,
    cfg: dict,
    limit: int | None = None,
) -> tuple[list, list[dict]]:
    """返回 (历史消息 lc 列表, 本次触发压缩的事件列表)。达到阈值或历史预算时自动压缩，不弹窗。

    触发条件（任一满足且存在可压缩的旧消息 pending）：
    - 百分比：base_tokens / window >= auto_compact_pct（接近窗口上限）；
    - 历史预算：summary + history >= HISTORY_SOFT_CAP（12k / 省 token 模式 6k）——窗口再大也保持历史精简；
    - 条数兜底：pending >= PENDING_COUNT_FALLBACK（16 条）。
    """
    saver = bool(cfg.get("saver_mode"))
    keep = SAVER_RECENT_KEEP if saver else RECENT_KEEP
    soft_cap = HISTORY_SOFT_CAP_SAVER if saver else HISTORY_SOFT_CAP
    hist_limit = limit if limit is not None else (SAVER_HISTORY_LIMIT if saver else HISTORY_LIMIT)
    pct_trigger = min(int(cfg.get("auto_compact_pct") or 80), 60 if saver else 100)

    conv = await _load_conv(db, session_id)
    summary_row = await db.get(ChatSummary, session_id)
    kept, summary_text, summary_tokens, history_tokens = _history_breakdown(conv, summary_row)
    history_total = summary_tokens + history_tokens
    base_tokens = (
        governance.estimate_tokens(system_text)
        + governance.estimate_tokens(kb_text)
        + history_total
        + governance.estimate_tokens(current_input)
    )
    pct = base_tokens / max(1, window) * 100
    upto = summary_row.upto_id if summary_row else 0
    pending = [m for m in conv[:-keep] if m.id > upto] if len(conv) > keep else []
    why: list[str] = []
    if pending:
        if pct >= pct_trigger:
            why.append("pct")
        if history_total >= soft_cap:
            why.append("history")
        if len(pending) >= PENDING_COUNT_FALLBACK:
            why.append("count")

    events: list[dict] = []
    if why:
        events = await _compact(
            db,
            session_id,
            target,
            keep_messages=keep,
            summarize=True,
            tool_min_chars=400 if saver else 800,
        )
        # 压缩后重新读取
        conv = await _load_conv(db, session_id)
        summary_row = await db.get(ChatSummary, session_id)
        kept, summary_text, _, _ = _history_breakdown(conv, summary_row)

    lc = _build_history_lc(kept, summary_text, hist_limit)
    return lc, events


def _compressed_payload(events: list[dict]) -> dict:
    turns = sum(int(e.get("count") or 0) for e in events if e.get("kind") == "turns")
    tools = sum(int(e.get("count") or 0) for e in events if e.get("kind") == "tools")
    # 只有早期对话摘要真正减少模型上下文；工具输出归档只影响本地存储与界面
    saved = sum(int(e.get("tokens_saved") or 0) for e in events if e.get("kind") == "turns")
    summary = ""
    for e in reversed(events):
        if e.get("kind") == "turns" and e.get("summary"):
            summary = e["summary"]
            break
    return {
        "events": events,
        "count": turns,
        "tool_count": tools,
        "saved_tokens": saved,
        "saved_text": governance.fmt_tokens(saved),
        "summary": summary[:240],
    }


async def _stream_plain(target: ChatTarget, lc_messages, run: AgentRun, ctx: RunContext):
    model = build_chat_model(target)
    async for chunk in model.astream(lc_messages):
        if ctx.cancel.is_set():
            run.stopped = True
            break
        _add_usage(run, getattr(chunk, "usage_metadata", None))
        text = _chunk_text(chunk)
        if not text:
            continue
        run.text_parts.append(text)
        yield _sse("token", {"text": text})


async def _stream_agent(
    target: ChatTarget,
    lc_messages,
    tool_names: list[str],
    run: AgentRun,
    ctx: RunContext,
    error_box: dict,
):
    """跑 LangGraph ReAct 图。图在独立任务里推进，事件经队列汇出，便于同时转发审批/工具事件。"""
    graph = build_agent_graph(target, tool_names)
    queue: asyncio.Queue = asyncio.Queue()
    ctx.emit = lambda ev, data: queue.put_nowait((ev, data))
    started: dict[str, float] = {}

    async def pump() -> None:
        stream = None
        try:
            stream = graph.astream(
                {"messages": lc_messages},
                stream_mode=["messages", "updates"],
                config={"recursion_limit": RECURSION_LIMIT},
            )
            async for mode, payload in stream:
                if ctx.cancel.is_set():
                    run.stopped = True
                    break
                if mode == "messages":
                    chunk, meta = payload
                    if meta.get("langgraph_node") != "agent" or not isinstance(
                        chunk, (AIMessageChunk, AIMessage)
                    ):
                        continue
                    _add_usage(run, getattr(chunk, "usage_metadata", None))
                    text = _chunk_text(chunk)
                    if not text:
                        continue
                    run.text_parts.append(text)
                    queue.put_nowait(("token", {"text": text}))
                elif mode == "updates":
                    for node, update in (payload or {}).items():
                        messages = (update or {}).get("messages") or []
                        for msg in messages:
                            if node == "agent" and isinstance(msg, AIMessage):
                                for tc in msg.tool_calls or []:
                                    call_id = tc.get("id") or f"call_{len(run.tool_calls) + 1}"
                                    call = {
                                        "id": call_id,
                                        "name": tc.get("name", ""),
                                        "args": tc.get("args") or {},
                                        "output": None,
                                        "error": False,
                                        "duration_ms": None,
                                    }
                                    run.tool_calls.append(call)
                                    started[call_id] = time.perf_counter()
                                    queue.put_nowait(
                                        ("tool_call", {"id": call_id, "name": call["name"], "args": call["args"]})
                                    )
                            elif node == "tools":
                                call_id = getattr(msg, "tool_call_id", "") or ""
                                call = next((c for c in run.tool_calls if c["id"] == call_id), None)
                                output = _to_text(getattr(msg, "content", ""))
                                is_error = getattr(msg, "status", "success") == "error"
                                duration = None
                                if call_id in started:
                                    duration = int((time.perf_counter() - started.pop(call_id)) * 1000)
                                snippet = output[:MAX_OUTPUT_CHARS]
                                if call is not None:
                                    call["output"] = snippet
                                    call["error"] = is_error
                                    call["duration_ms"] = duration
                                queue.put_nowait(
                                    (
                                        "tool_result",
                                        {
                                            "id": call_id,
                                            "name": getattr(msg, "name", "") or (call or {}).get("name", ""),
                                            "output": snippet,
                                            "error": is_error,
                                            "duration_ms": duration,
                                        },
                                    )
                                )
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            error_box["message"] = _friendly_error(exc)
            queue.put_nowait(("error", {"message": error_box["message"]}))
        finally:
            aclose = getattr(stream, "aclose", None)
            if aclose is not None:
                try:
                    await aclose()
                except Exception:  # noqa: BLE001
                    pass
            queue.put_nowait((None, None))

    task = asyncio.create_task(pump())
    try:
        while True:
            ev, data = await queue.get()
            if ev is None:
                break
            yield ev, data
    finally:
        if not task.done():
            task.cancel()
            try:
                await task
            except Exception:  # noqa: BLE001
                pass


async def _build_system_text(
    session_id: str,
    target: ChatTarget,
    tool_names: list[str],
    *,
    kb_injected: bool = False,
    selection_block: str = "",
) -> str:
    try:
        ws = await load_workspace_config()
        workspace_root = str(ws["root"])
    except Exception:  # noqa: BLE001
        workspace_root = ""
    has_kb = await kb.count_documents() > 0
    base = system_prompt(
        tool_names,
        model=target.model,
        base_url=target.base_url,
        workspace_root=workspace_root,
        has_kb=has_kb,
        kb_injected=kb_injected,
        selection_block=selection_block,
    )
    extras: list[str] = []
    try:
        mem = await session_state.get_memory(session_id)
        plan = await session_state.get_active_plan(session_id)
        block = session_state.memory_block(mem, plan)
        if block:
            extras.append(block)
        long_term = await session_state.memories_block()
        if long_term:
            extras.append(long_term)
    except Exception:  # noqa: BLE001
        pass
    return "\n\n".join([base, *extras])


async def context_snapshot(session_id: str, draft: str = "") -> dict:
    """当前会话的上下文 / 预算 / 消耗 / 压缩记录快照（供进度条与侧栏使用）。

    估算原则：token 构成与窗口用量为本地规则估算；最近一次回复若有模型返回的真实 usage，
    用量以 usage 为参考并标注来源。窗口上限按模型名自动匹配或在设置里手动指定。
    """
    async with SessionLocal() as db:
        session = await db.get(ChatSession, session_id)
        if session is None:
            return {}
        target = await _resolve_target(db)
        cfg = await governance.get_gov_config(db)
        model = target.model if target else ""
        winfo = governance.resolve_window(cfg, model)
        window = max(1, int(winfo["window"]))
        tool_names = await enabled_tool_names(db)
        selection_block = ""
        if draft:
            try:
                _, selection_block = await selector.select_for_turn(
                    db, draft, tool_names, saver=bool(cfg.get("saver_mode"))
                )
            except Exception:  # noqa: BLE001
                selection_block = ""
        try:
            system_text = (
                await _build_system_text(session_id, target, tool_names, selection_block=selection_block)
                if target
                else ""
            )
        except Exception:  # noqa: BLE001
            system_text = ""
        conv = await _load_conv(db, session_id)
        summary_row = await db.get(ChatSummary, session_id)
        kept, summary_text, summary_tokens, history_tokens = _history_breakdown(conv, summary_row)
        last_asst = next((m for m in reversed(conv) if m.role == "assistant"), None)
        system_tokens = governance.estimate_tokens(system_text)
        input_tokens = governance.estimate_tokens(draft)
        est_total = system_tokens + summary_tokens + history_tokens + input_tokens

        compactions = await governance.list_compactions(db, session_id, limit=15)
        usage = await governance.session_usage(db, session_id)
        last_usage = usage.get("last") or {}
        last_prompt = int(last_usage.get("last_prompt_tokens") or 0)
        # 只有「最后一次模型调用的输入规模」且之后没发生过压缩，才能代表下一次请求的规模
        usage_fresh = bool(last_prompt > 0 and not last_usage.get("estimated") and last_asst is not None)
        if usage_fresh and compactions:
            msg_ts = _ts(last_asst.created_at)
            comp_ts = _ts(compactions[0].get("created_at"))
            if msg_ts is not None and comp_ts is not None and comp_ts > msg_ts:
                usage_fresh = False
        if usage_fresh:
            calibrated = last_prompt + input_tokens
            if calibrated >= est_total:
                used = calibrated
                source = "usage"
            else:
                used = est_total
                source = "estimate"
        else:
            used = est_total
            source = "estimate"
        used_base = max(0, used - input_tokens)
        percent = round(min(999.0, used / window * 100), 1)
        remaining_pct = max(0.0, 100.0 - percent)

        budget_limit = await governance.get_budget(session_id)
        budget_used = int(usage.get("total_tokens") or 0)
        budget = governance.budget_out(budget_limit, budget_used)

        remembered = await governance.remembered_approvals(session_id)
        samples = await governance.duration_samples(5)
        saver_mode = bool(cfg.get("saver_mode"))
        return {
            "session_id": session_id,
            "model": model,
            "window": window,
            "window_source": winfo["source"],
            "window_estimated": bool(winfo.get("estimated_window")),
            "used": used,
            "used_base": used_base,
            "input_tokens": input_tokens,
            "percent": percent,
            "remaining_percent": round(remaining_pct, 1),
            "source": source,
            "estimated": source != "usage",
            "low": remaining_pct < 10,
            "breakdown": {
                "system": system_tokens,
                "summary": summary_tokens,
                "history": history_tokens,
                "input": input_tokens,
            },
            "breakdown_note": "明细为本地估算（按字符折算）：系统提示、早期摘要、近期对话与当前输入之和",
            "history_soft_cap": HISTORY_SOFT_CAP_SAVER if saver_mode else HISTORY_SOFT_CAP,
            "auto_compact_pct": int(cfg.get("auto_compact_pct") or 80),
            "warn_pct": governance.WARN_PCT,
            "danger_pct": governance.DANGER_PCT,
            "saver_mode": saver_mode,
            "step_timeout": int(cfg.get("step_timeout") or 60),
            "show": {
                "context": bool(cfg.get("show_context")),
                "cost": bool(cfg.get("show_cost")),
                "complexity": bool(cfg.get("show_complexity")),
            },
            "usage": usage,
            "budget": budget,
            "compactions": compactions,
            "remembered_approvals": remembered,
            "duration_factor": round(governance.current_factor(), 2),
            "duration_samples": samples,
            "estimated_label": "估算",
        }


async def _estimate_usage_fallback(lc_messages: list, content: str, run: AgentRun) -> dict:
    """模型没有返回 usage 时，按字符估算本次输入/输出 token，并标注 estimated=True。"""
    if run.usage and (run.usage.get("prompt_tokens") or run.usage.get("completion_tokens")):
        lp = int(run.usage.get("last_prompt_tokens") or run.usage.get("prompt_tokens") or 0)
        return {
            "prompt_tokens": int(run.usage.get("prompt_tokens") or 0),
            "completion_tokens": int(run.usage.get("completion_tokens") or 0),
            "last_prompt_tokens": lp,
            "model_calls": int(run.usage.get("model_calls") or 1),
            "estimated": False,
        }
    prompt_tokens = sum(governance.estimate_tokens(_lc_text(m)) for m in lc_messages)
    for c in run.tool_calls:
        prompt_tokens += governance.estimate_tokens(c.get("output") or "")
    completion_tokens = governance.estimate_tokens(run.text)
    return {
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "last_prompt_tokens": prompt_tokens,
        "model_calls": 1,
        "estimated": True,
    }


def _budget_payload(limit: int, used: int) -> dict:
    return governance.budget_out(limit, used)


async def _stream_reply(
    session_id: str,
    content: str,
    *,
    attachments: list[ChatAttachment] | None = None,
    force_budget: bool = False,
    ctx: RunContext | None = None,
    assistant_prompt: str | None = None,
    picked_skills: list[str] | None = None,
    picked_tools: list[str] | None = None,
    quick: list[str] | None = None,
):
    ctx = ctx or RunContext(session_id=session_id)
    _ACTIVE.setdefault(session_id, ctx)
    ctx_token = CURRENT_CTX.set(ctx)
    started = time.perf_counter()
    run = AgentRun()
    error: str | None = None
    attach_text, attach_items = await _attachment_context(attachments)
    if not content.strip() and attach_items:
        content = "请处理我上传的文件"
    try:
        async with SessionLocal() as db:
            session = await db.get(ChatSession, session_id)
            if session is None:
                yield _sse("error", {"message": "会话不存在"})
                yield _sse("done", {"ok": False})
                return

            target = await _resolve_target(db)
            cfg: dict = {}
            window = 128_000
            budget_limit = 0
            usage_before: dict = {"total_tokens": 0}
            if target is not None:
                cfg = await governance.get_gov_config(db)
                winfo = governance.resolve_window(cfg, target.model)
                window = max(1, int(winfo["window"]))
                budget_limit = await governance.get_budget(session_id)
                usage_before = await governance.session_usage(db, session_id)
                # 预算用尽：不消耗、不写入本轮消息，暂停并询问是否继续
                if budget_limit > 0 and usage_before["total_tokens"] >= budget_limit and not force_budget:
                    yield _sse(
                        "budget_paused",
                        {
                            "paused": True,
                            "budget": _budget_payload(budget_limit, usage_before["total_tokens"]),
                            "usage": usage_before,
                            "message": "会话预算已用尽，已暂停：请选择继续本次、提高预算或停止。",
                        },
                    )
                    yield _sse("done", {"ok": False, "budget_paused": True})
                    return

            # 输入框左侧面板里用户主动选择的技能 / 工具 / 快捷控制
            picks_meta, picks_block, forced_tools, pick_flags = {}, "", [], set()
            if assistant_prompt is None and (picked_skills or picked_tools or quick):
                try:
                    from app.api.tools import blocked_reason

                    async def _is_blocked_tool(name: str) -> bool:
                        return await blocked_reason(name, db) is not None

                    picks_meta, picks_block, forced_tools, pick_flags = await selector.resolve_user_picks(
                        db,
                        skills=picked_skills or [],
                        tools=picked_tools or [],
                        quick=quick or [],
                        blocked_check=_is_blocked_tool,
                    )
                except Exception:  # noqa: BLE001 —— 主动选择解析失败不影响正常对话
                    picks_meta, picks_block, forced_tools, pick_flags = {}, "", [], set()
                if "saver" in pick_flags:
                    cfg = {**cfg, "saver_mode": True}

            complexity = governance.analyze_complexity(content)
            user_meta_obj: dict = {}
            if attach_items:
                user_meta_obj["attachments"] = attach_items
            if picks_meta:
                user_meta_obj["picks"] = picks_meta
            user_meta = json.dumps(user_meta_obj, ensure_ascii=False) if user_meta_obj else None
            db.add(Message(session_id=session_id, role="user", content=content, meta=user_meta))
            if session.title == "新对话":
                session.title = content[:24] + ("…" if len(content) > 24 else "")
            session.updated_at = datetime.now(timezone.utc)
            await db.commit()
            yield _sse("complexity", {"complexity": complexity})

            if target is None:
                yield _sse(
                    "error",
                    {"message": "还没有配置模型：请到「设置」里添加一个模型供应商（Base URL / API Key / 模型名）"},
                )
                yield _sse("done", {"ok": False})
                return

            tool_names = await enabled_tool_names(db)
            if assistant_prompt is not None:
                tool_names = [n for n in tool_names if n.startswith("setup_")]
            else:
                # 用户主动选的工具本轮临时可用（即使它平时关着；被系统阻断的已在解析时剔除）
                for t in forced_tools:
                    if t not in tool_names:
                        tool_names.append(t)
            sources: list[dict] = []
            kb_text = ""
            if "kb_search" in tool_names and assistant_prompt is None:
                try:
                    hits = await kb.prefetch_for_chat(content, top_k=4)
                except Exception:  # noqa: BLE001
                    hits = []
                if hits:
                    kb_text, sources = kb.format_context(hits)
                    run.sources = sources
            selection: dict = {}
            selection_block = ""
            if assistant_prompt is None:
                try:
                    selection, selection_block = await selector.select_for_turn(
                        db, content, tool_names, saver=bool(cfg.get("saver_mode"))
                    )
                except Exception:  # noqa: BLE001 —— 预选失败不影响正常对话
                    selection, selection_block = {}, ""
                prefer = list(forced_tools) + list(selection.get("tools") or [])
                if prefer:
                    # 只调整工具定义顺序（主动选 / 推荐在前），不减少可用工具
                    tool_names = selector.order_tools(tool_names, prefer)
            system_block = "\n\n".join(b for b in (picks_block, selection_block) if b)
            system_text = await _build_system_text(
                session_id, target, tool_names, kb_injected=bool(kb_text), selection_block=system_block
            )
            if assistant_prompt is not None:
                system_text = assistant_prompt + "\n\n" + system_text
            lc_messages: list = [SystemMessage(content=system_text)]
            if kb_text:
                lc_messages.append(SystemMessage(content=kb_text))
            if attach_text:
                lc_messages.append(SystemMessage(content=attach_text))

            history_lc, comp_events = await _prepare_history(
                db,
                session_id,
                target,
                system_text=system_text,
                kb_text=kb_text,
                current_input=content,
                window=window,
                cfg=cfg,
            )
            lc_messages += history_lc
            compressed = _compressed_payload(comp_events) if comp_events else None
            if compressed:
                yield _sse("compressed", compressed)
            if sources:
                yield _sse("sources", {"sources": sources})

            error_box: dict = {}
            from app.tools.base import get_spec

            def _tool_label(name: str) -> str:
                spec = get_spec(name) if name else None
                return (spec.display_name if spec else name) or "工具"

            step_seq = 0
            answered = False

            def _step(phase: str, label: str, **extra) -> str:
                nonlocal step_seq
                step_seq += 1
                return _sse("step", {"id": step_seq, "phase": phase, "label": label, **extra})

            if selection:
                yield _sse("selection", selection)
            think_label = "正在思考…"
            yield _step("thinking", think_label)

            if tool_names:
                async for ev, data in _stream_agent(target, lc_messages, tool_names, run, ctx, error_box):
                    if ev == "token":
                        if not answered:
                            answered = True
                            yield _step("answer", "正在组织回答…")
                        yield _sse("token", data)
                    elif ev == "tool_call":
                        name = data.get("name") or ""
                        yield _step("tool_call", f"正在调用「{_tool_label(name)}」", tool=name, id=data.get("id"))
                        yield _sse("tool_call", data)
                    elif ev == "tool_result":
                        name = data.get("name") or ""
                        if name and name not in SKIP_STEP_TOOLS:
                            await session_state.record_step(
                                session_id, name, summarize_output(data.get("output", ""))
                            )
                        yield _step("tool_result", f"已执行「{_tool_label(name)}」", tool=name, id=data.get("id"),
                                    error=bool(data.get("error")))
                        yield _sse("tool_result", data)
                    elif ev == "approval":
                        title = (data or {}).get("title") or "操作"
                        yield _step("approval", f"等待你确认：{title}")
                        yield _sse(ev, data)
                    elif ev == "approval_resolved":
                        if (data or {}).get("decision") == "approve":
                            yield _step("execute", "已确认，正在执行…")
                        else:
                            yield _step("execute", "已拒绝该操作")
                        yield _sse(ev, data)
                    elif ev == "risk_alert":
                        kinds = "、".join((data or {}).get("kind_labels") or [])
                        if (data or {}).get("blocked"):
                            yield _step("risk", f"已安全拦截：{kinds or '风险操作'}")
                        elif not (data or {}).get("merged"):
                            yield _step("risk", f"风险预警：{kinds or '需确认'}")
                        yield _sse(ev, data)
                    elif ev in ("approval_remembered", "step_slow", "step_slow_resolved"):
                        yield _sse(ev, data)
                    elif ev == "error":
                        error = data.get("message")
                        yield _step("error", "执行出错")
                        yield _sse("error", data)
            else:
                try:
                    async for sse in _stream_plain(target, lc_messages, run, ctx):
                        if "event: token" in sse and not answered:
                            answered = True
                            yield _step("answer", "正在组织回答…")
                        yield sse
                except Exception as exc:  # noqa: BLE001
                    error = _friendly_error(exc)
                    yield _step("error", "执行出错")
                    yield _sse("error", {"message": error})

            usage_meta = await _estimate_usage_fallback(lc_messages, content, run)
            run.usage = usage_meta
            duration_ms = int((time.perf_counter() - started) * 1000)
            meta_obj: dict = {
                "tool_calls": run.tool_calls,
                "duration_ms": duration_ms,
                "usage": usage_meta,
                "complexity": complexity,
            }
            if run.stopped:
                meta_obj["stopped"] = True
            if run.sources:
                meta_obj["sources"] = run.sources
            if compressed:
                meta_obj["compressed"] = compressed
            if selection:
                meta_obj["selection"] = selection

            total_used_after = int(usage_before.get("total_tokens") or 0) + int(usage_meta["prompt_tokens"]) + int(
                usage_meta["completion_tokens"]
            )
            meta_obj["cum_tokens"] = total_used_after

            if run.text or run.tool_calls:
                reply = Message(
                    session_id=session_id,
                    role="assistant",
                    content=run.text,
                    meta=json.dumps(meta_obj, ensure_ascii=False),
                )
                db.add(reply)
                session.updated_at = datetime.now(timezone.utc)
                await db.commit()
                await db.refresh(reply)
                yield _sse(
                    "usage",
                    {
                        "last": usage_meta,
                        "usage": await governance.session_usage(db, session_id),
                        "budget": _budget_payload(budget_limit, total_used_after),
                        "cum_tokens": total_used_after,
                    },
                )
                yield _sse(
                    "done",
                    {"ok": error is None, "stopped": run.stopped, "message": message_out(reply)},
                )
            else:
                yield _sse("done", {"ok": False, "stopped": run.stopped})
    finally:
        if _ACTIVE.get(session_id) is ctx:
            _ACTIVE.pop(session_id, None)
        CURRENT_CTX.reset(ctx_token)


@router.post("/{session_id}/chat")
async def chat(session_id: str, body: ChatIn, db: AsyncSession = Depends(get_db)):
    session = await db.get(ChatSession, session_id)
    if session is None:
        raise HTTPException(404, "会话不存在")
    content = body.content.strip()
    if not content:
        raise HTTPException(400, "内容不能为空")
    if session_id in _ACTIVE:
        raise HTTPException(409, "该会话正在生成中，请等待当前回答结束，或先点击「停止」再发送")
    ctx = RunContext(session_id=session_id)
    # 先占用再开始流，避免同一会话并发两条流互相覆盖上下文、消息交错
    _ACTIVE[session_id] = ctx
    return StreamingResponse(
        _stream_reply(
            session_id,
            content,
            attachments=body.attachments,
            force_budget=body.force_budget,
            ctx=ctx,
            picked_skills=body.skills,
            picked_tools=body.tools,
            quick=body.quick,
        ),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/{session_id}/stop")
async def stop_chat(session_id: str) -> dict:
    """停止该会话正在进行的生成：置位取消信号，并拒绝所有待确认的审批，尽快收尾。"""
    ctx = _ACTIVE.get(session_id)
    if ctx is None:
        return {"ok": True, "active": False}
    ctx.stop()
    return {"ok": True, "active": True}


@router.post("/{session_id}/slow")
async def slow_step_choice(session_id: str, body: SlowIn) -> dict:
    """慢步骤提示的处理：continue（继续等待）/ skip（跳过这一步）/ abort（中止任务）。"""
    ctx = _ACTIVE.get(session_id)
    if ctx is None:
        raise HTTPException(404, "当前没有正在执行的对话")
    ok = ctx.resolve_slow(body.call_id, body.action)
    return {"ok": ok, "action": body.action, "call_id": body.call_id}


@router.get("/{session_id}/context")
async def get_context(session_id: str, draft: str = "") -> dict:
    snap = await context_snapshot(session_id, draft=draft)
    if not snap:
        raise HTTPException(404, "会话不存在")
    return snap


@router.post("/{session_id}/compress")
async def compress_now(session_id: str, db: AsyncSession = Depends(get_db)) -> dict:
    """手动「立即压缩」：把最近 4 条之外的早期对话合并成结构化阶段摘要，并归档旧消息里的工具输出。"""
    session = await db.get(ChatSession, session_id)
    if session is None:
        raise HTTPException(404, "会话不存在")
    target = await _resolve_target(db)
    if target is None:
        raise HTTPException(400, "还没有配置模型，无法生成摘要")
    cfg = await governance.get_gov_config(db)
    events = await _compact(
        db,
        session_id,
        target,
        keep_messages=MANUAL_KEEP,
        summarize=True,
        tool_min_chars=400 if cfg.get("saver_mode") else 800,
    )
    turns_events = [e for e in events if e.get("kind") == "turns"]
    tools_events = [e for e in events if e.get("kind") == "tools"]
    # 只有早期对话摘要真正减少模型上下文；工具输出归档不计入节省的 token
    saved = sum(int(e.get("tokens_saved") or 0) for e in turns_events)
    parts: list[str] = []
    if turns_events:
        count = sum(int(e.get("count") or 0) for e in turns_events)
        parts.append(f"已压缩 {count} 条早期消息，节省约 {governance.fmt_tokens(saved)} token（估算）")
    if tools_events:
        count = sum(int(e.get("count") or 0) for e in tools_events)
        parts.append(f"归档 {count} 条旧消息里的工具输出（原文可回看）")
    if not parts:
        parts.append("当前没有可压缩的更早对话")
    snap = await context_snapshot(session_id)
    return {
        "ok": True,
        "events": events,
        "saved_tokens": saved,
        "saved_text": governance.fmt_tokens(saved),
        "message": "；".join(parts),
        "context": snap,
    }
