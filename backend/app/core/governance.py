"""上下文、成本、复杂度与耗时治理。

原则：
- 全部为本地规则估算，不额外调用模型（只有「早期对话阶段摘要」在触发压缩时调用一次模型）；
- 所有估算值都在接口里带 estimated / 「估算」标注，不伪装成精确值；
- 每个指标都有开关（show_context / show_cost / show_complexity）；
- 配置、预算、批准记忆、时长校准样本都存本地 KV，数据不出本机。
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.kv import kv_get, kv_set, loads
from app.db.models import Compaction, Message, ToolArchive
from app.db.session import SessionLocal

DEFAULT_WINDOW = 128_000
WARN_PCT = 80
DANGER_PCT = 95
MIN_COMPACT_PCT = 50
MAX_COMPACT_PCT = 95

KEY_WINDOW = "gov.context_window"  # 0 = 自动按模型名匹配
KEY_AUTO_PCT = "gov.auto_compact_pct"
KEY_STEP_TIMEOUT = "gov.step_timeout"
KEY_SAVER = "gov.saver_mode"
KEY_SHOW_CONTEXT = "gov.show_context"
KEY_SHOW_COST = "gov.show_cost"
KEY_SHOW_COMPLEXITY = "gov.show_complexity"
KEY_BUDGET_PREFIX = "gov.budget."
KEY_APPROVAL_PREFIX = "gov.approvals."
KEY_NET_HOSTS_PREFIX = "gov.net_hosts."
KEY_SAMPLES = "gov.duration_samples"

DEFAULT_GOV: dict[str, Any] = {
    "context_window": 0,
    "auto_compact_pct": 80,
    "step_timeout": 60,
    "saver_mode": False,
    "show_context": True,
    "show_cost": True,
    "show_complexity": True,
}

# ---------------------------------------------------------------------------
# token 估算（无 tokenizer 依赖；usage 可用时以 usage 为准）
# ---------------------------------------------------------------------------

_CJK_RE = re.compile(r"[\u3000-\u303f\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uff00-\uffef]")


def estimate_tokens(text: str | None) -> int:
    """粗略估算 token：中文约 0.7 token/字，其它字符约 4 字符/token。"""
    if text is None:
        return 0
    s = str(text)
    if not s:
        return 0
    if len(s) > 200_000:
        s = s[:200_000]
    cjk = len(_CJK_RE.findall(s))
    other = len(s) - cjk
    return max(1, int(cjk * 0.7 + other / 4.0 + 0.999))


def fmt_tokens(n: int | float) -> str:
    n = int(n or 0)
    if n >= 1000:
        return f"{n / 1000:.1f}k"
    return str(n)


def fmt_seconds_range(lo: int, hi: int) -> str:
    """把秒区间格式化成「2-4 分钟」这类区间（不输出精确秒）。"""

    def body(sec: int, unit_sec: int) -> str:
        return str(max(1, int(round(sec / unit_sec))))

    if hi < 60:
        return "不到 1 分钟"
    if hi < 120:
        return "1-2 分钟"
    lo_min = max(1, int(round(lo / 60)))
    hi_min = max(lo_min + 1, int(round(hi / 60)))
    return f"{lo_min}-{hi_min} 分钟"


# ---------------------------------------------------------------------------
# 配置
# ---------------------------------------------------------------------------


async def _get(db: AsyncSession, key: str, default: str) -> str:
    val = await kv_get(db, key, None)
    return default if val is None else val


def _as_bool(val: str | None, default: bool) -> bool:
    if val is None:
        return default
    return str(val).strip().lower() in ("1", "true", "yes", "on")


def _as_int(val: str | None, default: int) -> int:
    try:
        return int(str(val).strip())
    except Exception:  # noqa: BLE001
        return default


async def get_gov_config(db: AsyncSession | None = None) -> dict[str, Any]:
    if db is None:
        async with SessionLocal() as s:
            return await get_gov_config(s)
    pct = _as_int(await kv_get(db, KEY_AUTO_PCT, None), DEFAULT_GOV["auto_compact_pct"])
    timeout = _as_int(await kv_get(db, KEY_STEP_TIMEOUT, None), DEFAULT_GOV["step_timeout"])
    return {
        "context_window": max(0, _as_int(await kv_get(db, KEY_WINDOW, None), 0)),
        "auto_compact_pct": min(MAX_COMPACT_PCT, max(MIN_COMPACT_PCT, pct)),
        "step_timeout": min(600, max(5, timeout)),
        "saver_mode": _as_bool(await kv_get(db, KEY_SAVER, None), False),
        "show_context": _as_bool(await kv_get(db, KEY_SHOW_CONTEXT, None), True),
        "show_cost": _as_bool(await kv_get(db, KEY_SHOW_COST, None), True),
        "show_complexity": _as_bool(await kv_get(db, KEY_SHOW_COMPLEXITY, None), True),
    }


async def save_gov_config(db: AsyncSession, patch: dict[str, Any]) -> dict[str, Any]:
    mapping = {
        "context_window": (KEY_WINDOW, lambda v: str(max(0, int(v)))),
        "auto_compact_pct": (KEY_AUTO_PCT, lambda v: str(min(MAX_COMPACT_PCT, max(MIN_COMPACT_PCT, int(v))))),
        "step_timeout": (KEY_STEP_TIMEOUT, lambda v: str(min(600, max(5, int(v))))),
        "saver_mode": (KEY_SAVER, lambda v: "1" if v else "0"),
        "show_context": (KEY_SHOW_CONTEXT, lambda v: "1" if v else "0"),
        "show_cost": (KEY_SHOW_COST, lambda v: "1" if v else "0"),
        "show_complexity": (KEY_SHOW_COMPLEXITY, lambda v: "1" if v else "0"),
    }
    for field, (key, caster) in mapping.items():
        if field in patch and patch[field] is not None:
            await kv_set(db, key, caster(patch[field]))
    return await get_gov_config(db)


# ---------------------------------------------------------------------------
# 上下文窗口
# ---------------------------------------------------------------------------

_WINDOW_HINTS: list[tuple[str, int]] = [
    ("deepseek-reasoner", 65_536),
    ("deepseek-chat", 65_536),
    ("deepseek", 65_536),
    ("qwen-long", 1_000_000),
    ("qwen", 131_072),
    ("glm-4-long", 1_000_000),
    ("glm", 128_000),
    ("moonshot", 128_000),
    ("kimi", 128_000),
    ("gpt-4.1", 1_000_000),
    ("gpt-4o", 128_000),
    ("gpt-4", 128_000),
    ("o3", 200_000),
    ("claude", 200_000),
    ("gemini", 1_000_000),
    ("llama", 128_000),
]


def auto_window(model: str) -> int:
    m = (model or "").lower()
    for key, val in _WINDOW_HINTS:
        if key in m:
            return val
    return DEFAULT_WINDOW


def resolve_window(cfg: dict[str, Any], model: str) -> dict[str, Any]:
    manual = int(cfg.get("context_window") or 0)
    if manual > 0:
        return {"window": manual, "source": "manual", "model": model, "estimated_window": False}
    return {
        "window": auto_window(model),
        "source": "auto",
        "model": model,
        "estimated_window": True,  # 按模型名匹配，属于推算
    }


# ---------------------------------------------------------------------------
# 复杂度分析（纯规则，不调模型）
# ---------------------------------------------------------------------------

_SIMPLE_RE = re.compile(
    r"^(你好|您好|嗨|hi|hello|谢谢|多谢|thanks|在吗|你是谁|你是什么模型|早上好|晚上好|早上好呀|再见|拜拜|好的|ok)[!！。.\s?？~～]*$",
    re.I,
)
_ARTIFACT_WORDS = (
    "ppt", "pptx", "幻灯片", "演示文稿", "word", "docx", "excel", "xlsx", "pdf", "图表", "图片",
    "报告", "周报", "月报", "简报", "文档", "表格",
)
_PRODUCE_WORDS = ("生成", "制作", "导出", "做成", "输出", "创建", "写一份", "写个", "画", "转成", "转换为", "整理成", "汇总成", "保存为")
_ANALYZE_WORDS = ("汇总", "统计", "分析", "计算", "对比", "比较", "排序", "筛选", "求和", "按区域", "按部门", "按地区", "分组", "清洗", "建模", "预测", "算一下", "跑一下", "运行", "执行", "python", "代码", "脚本")
_READ_WORDS = ("文件", "目录", "文件夹", "工作区", "读取", "读一下", "打开", "查看", "列出", "列目录", "搜索", "查找", "知识库", "本地")
_NET_WORDS = ("搜索", "搜一下", "查一下", "查询", "最新", "新闻", "热点", "网页", "网址", "链接", "抓取", "爬取", "调研", "联网", "上网", "浏览器", "官网", "行情", "天气")
_WRITE_WORDS = ("写入", "保存", "修改", "改写", "删除", "移动", "重命名", "新建")
_MULTI_RE = re.compile(r"(先.{1,30}?(再|然后|接着|最后))|(第一步)|(并且.{1,20}?(然后|再))|(分别)|(逐一)|(每个)")
_BATCH_WORDS = ("批量", "所有", "全部", "每一个", "逐一", "分别", "多个")
_BUILD_WORDS = ("网站", "网页", "小程序", "app", "插件", "接口", "api", "爬虫", "前端页面", "后端服务", "游戏", "写一个程序", "写个程序", "写一个工具")
_PLAN_WORDS = ("梳理", "规划", "拆解", "方案", "路线图", "排期", "迭代", "学习计划", "开发计划", "任务清单", "优先级")


def _has_any(text: str, words: tuple[str, ...]) -> bool:
    return any(w in text for w in words)


def analyze_complexity(text: str) -> dict[str, Any]:
    """返回 {level, label, summary, est_steps:[lo,hi], needs_plan, reasons, basis}。"""
    raw = (text or "").strip()
    low = raw.lower()
    reasons: list[str] = []

    if not raw:
        return {
            "level": "simple", "label": "简单", "summary": "复杂度：简单 · 直接回答",
            "est_steps": [0, 0], "needs_plan": False, "reasons": ["空输入"], "basis": "规则判断",
        }
    if _SIMPLE_RE.match(raw) or (len(raw) <= 8 and not _has_any(low, _READ_WORDS + _NET_WORDS + _PRODUCE_WORDS + _WRITE_WORDS)):
        return {
            "level": "simple", "label": "简单", "summary": "复杂度：简单 · 直接回答",
            "est_steps": [0, 0], "needs_plan": False, "reasons": ["日常对话或无需外部信息"], "basis": "规则判断",
        }

    has_produce = _has_any(low, _PRODUCE_WORDS)
    has_artifact = _has_any(low, _ARTIFACT_WORDS)
    has_analyze = _has_any(low, _ANALYZE_WORDS)
    has_read = _has_any(low, _READ_WORDS)
    has_net = _has_any(low, _NET_WORDS)
    has_write = _has_any(low, _WRITE_WORDS)
    has_multi = bool(_MULTI_RE.search(low))
    has_batch = _has_any(low, _BATCH_WORDS)
    has_build = _has_any(low, _BUILD_WORDS)
    has_plan_text = _has_any(low, _PLAN_WORDS)

    if has_artifact:
        reasons.append("需要生成交付物")
    if has_multi or has_batch:
        reasons.append("包含多步/批量要求")
    if has_read and has_analyze:
        reasons.append("需要读取并分析文件/数据")
    if has_net:
        reasons.append("需要外部信息")
    if has_build:
        reasons.append("需要开发/实现功能")
    if has_plan_text:
        reasons.append("需要规划/拆解多步内容")

    complex_hit = False
    # 交付物 + 读/分析/联网/多步 → 复杂；仅「创建一个文件」这类单一写操作不升级为复杂（保守但不过度）
    if has_artifact and (has_produce or has_read or has_analyze or has_net or has_write or len(raw) > 24):
        complex_hit = True
    elif has_produce and (has_analyze or has_net or (has_read and len(raw) > 30)):
        complex_hit = True
    if has_build and len(raw) > 10:
        complex_hit = True
    if has_plan_text and len(raw) > 60:
        complex_hit = True
    if has_read and has_analyze and (has_produce or has_artifact or has_write or has_batch):
        complex_hit = True
    if has_multi and len(raw) > 14 and (has_read or has_analyze or has_net or has_produce):
        complex_hit = True
    if has_batch and (has_read or has_net or has_analyze):
        complex_hit = True
    if sum(1 for x in (has_read, has_analyze, has_produce, has_net, has_write) if x) >= 4:
        complex_hit = True

    if complex_hit:
        signals = sum(1 for x in (has_read, has_analyze, has_produce, has_artifact, has_net, has_write, has_multi, has_batch, has_build, has_plan_text) if x)
        lo = min(8, max(4, 3 + signals // 2))
        hi = min(10, lo + 3)
        if not reasons:
            reasons.append("涉及多工具协作")
        return {
            "level": "complex", "label": "复杂",
            "summary": f"复杂度：复杂 · 预计 {lo}-{hi} 步（估算）",
            "est_steps": [lo, hi], "needs_plan": True, "reasons": reasons[:4], "basis": "规则判断",
        }

    if has_net or has_read or has_analyze or has_write or has_produce or has_artifact or has_build or has_plan_text or len(raw) > 60:
        if not reasons:
            reasons.append("需要调用工具获取信息或执行操作")
        return {
            "level": "medium", "label": "中等", "summary": "复杂度：中等 · 预计 1-3 步（估算）",
            "est_steps": [1, 3], "needs_plan": False, "reasons": reasons[:4], "basis": "规则判断",
        }

    return {
        "level": "simple", "label": "简单", "summary": "复杂度：简单 · 直接回答",
        "est_steps": [0, 0], "needs_plan": False, "reasons": ["凭已有知识即可回答"], "basis": "规则判断",
    }


# ---------------------------------------------------------------------------
# 计划步骤耗时估算与校准
# ---------------------------------------------------------------------------

_STEP_RULES: list[tuple[tuple[str, ...], int, int]] = [
    (("生成", "导出", "pptx", "ppt", "幻灯片", "docx", "word", "xlsx", "excel", "pdf", "图片", "图表"), 20, 45),
    (("分析", "汇总", "统计", "计算", "python", "代码", "脚本", "清洗"), 15, 40),
    (("搜索", "网页", "浏览", "抓取", "联网", "查询"), 12, 35),
    (("读", "查看", "列出", "检查", "目录", "确认"), 5, 15),
    (("写", "保存", "修改", "整理", "创建"), 10, 25),
]

_factor: float = 1.0


def estimate_step_seconds(text: str) -> tuple[int, int]:
    t = (text or "").lower()
    for keys, lo, hi in _STEP_RULES:
        if any(k in t for k in keys):
            return (lo, hi)
    return (10, 30)


def current_factor() -> float:
    return _factor


async def refresh_factor() -> float:
    global _factor
    async with SessionLocal() as db:
        samples = loads(await kv_get(db, KEY_SAMPLES, "[]"), [])
    ratios: list[float] = []
    if isinstance(samples, list):
        for s in samples[-20:]:
            if not isinstance(s, dict):
                continue
            est = (float(s.get("est_lo") or 0) + float(s.get("est_hi") or 0)) / 2
            act = float(s.get("actual") or 0)
            if est > 0 and act > 0:
                ratios.append(act / est)
    if ratios:
        ratios.sort()
        med = ratios[len(ratios) // 2]
        _factor = max(0.5, min(2.5, round(med, 3)))
    else:
        _factor = 1.0
    return _factor


async def record_plan_sample(est_lo: int, est_hi: int, actual_seconds: float) -> None:
    """任务结束后回填实际耗时，形成经验值用于校准后续估计。"""
    if actual_seconds <= 0 or est_hi <= 0:
        return
    async with SessionLocal() as db:
        samples = loads(await kv_get(db, KEY_SAMPLES, "[]"), [])
        if not isinstance(samples, list):
            samples = []
        samples.append(
            {
                "t": datetime.now(timezone.utc).isoformat(),
                "est_lo": int(est_lo),
                "est_hi": int(est_hi),
                "actual": round(float(actual_seconds), 1),
            }
        )
        await kv_set(db, KEY_SAMPLES, json.dumps(samples[-30:], ensure_ascii=False))
    await refresh_factor()


async def duration_samples(limit: int = 10) -> list[dict[str, Any]]:
    async with SessionLocal() as db:
        samples = loads(await kv_get(db, KEY_SAMPLES, "[]"), [])
    return samples[-limit:] if isinstance(samples, list) else []


# ---------------------------------------------------------------------------
# 会话预算
# ---------------------------------------------------------------------------


async def get_budget(session_id: str) -> int:
    if not session_id:
        return 0
    async with SessionLocal() as db:
        return max(0, _as_int(await kv_get(db, f"{KEY_BUDGET_PREFIX}{session_id}", None), 0))


def budget_out(limit: int, used: int) -> dict[str, Any]:
    """会话预算的统一展示结构（接口、上下文快照、流式事件共用）。"""
    limit = max(0, int(limit or 0))
    used = max(0, int(used or 0))
    return {
        "limit": limit,
        "used": used,
        "percent": round(min(999.0, used / limit * 100), 1) if limit > 0 else 0,
        "warn": bool(limit > 0 and used >= limit * 0.8 and used < limit),
        "exceeded": bool(limit > 0 and used >= limit),
    }


async def set_budget(session_id: str, limit: int) -> int:
    limit = max(0, int(limit or 0))
    async with SessionLocal() as db:
        await kv_set(db, f"{KEY_BUDGET_PREFIX}{session_id}", str(limit))
    return limit


# ---------------------------------------------------------------------------
# 用量统计（来自消息 meta 的 usage，或回退估算值）
# ---------------------------------------------------------------------------


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _usage_of(meta: dict[str, Any]) -> tuple[int, int, bool, int] | None:
    u = meta.get("usage")
    if not isinstance(u, dict):
        return None
    p = int(u.get("prompt_tokens") or 0)
    c = int(u.get("completion_tokens") or 0)
    if p + c <= 0:
        return None
    return p, c, bool(u.get("estimated")), int(u.get("last_prompt_tokens") or 0)


async def session_usage(db: AsyncSession, session_id: str) -> dict[str, Any]:
    rows = (
        await db.execute(
            select(Message).where(Message.session_id == session_id, Message.role == "assistant").order_by(Message.id.asc())
        )
    ).scalars().all()
    now = datetime.now(timezone.utc)
    cutoff5 = now - timedelta(minutes=5)
    total_p = total_c = total_est = 0
    calls = 0
    last: dict[str, Any] | None = None
    last5 = 0
    first_ts: datetime | None = None
    last_ts: datetime | None = None
    recent: list[dict[str, Any]] = []
    for m in rows:
        try:
            meta = json.loads(m.meta or "{}")
        except Exception:  # noqa: BLE001
            meta = {}
        u = _usage_of(meta)
        if u is None:
            continue
        p, c, est, last_prompt = u
        tok = p + c
        calls += 1
        total_est += tok
        total_p += p
        total_c += c
        ts = _as_utc(m.created_at)
        if ts is not None:
            first_ts = first_ts or ts
            last_ts = ts
            if ts >= cutoff5:
                last5 += tok
        last = {
            "prompt_tokens": p,
            "completion_tokens": c,
            "last_prompt_tokens": last_prompt,
            "estimated": est,
            "at": ts.isoformat() if ts else None,
        }
        recent.append({"t": ts.isoformat() if ts else None, "tokens": tok, "estimated": est})
    span_min = 1.0
    if first_ts and last_ts and last_ts > first_ts:
        span_min = max(1.0, (last_ts - first_ts).total_seconds() / 60.0)
    avg_per_min = total_est / max(1.0, span_min) if total_est else 0.0
    per_min_5 = last5 / 5.0
    spike = bool(per_min_5 >= 2000 and len(recent) >= 2 and per_min_5 >= max(3000.0, avg_per_min * 3))
    return {
        "total_tokens": total_est,
        "prompt_tokens": total_p,
        "completion_tokens": total_c,
        "calls": calls,
        "last": last,
        "last5m_tokens": last5,
        "rate_per_min": int(round(per_min_5)),
        "avg_per_min": int(round(avg_per_min)),
        "spike": spike,
        "estimated_note": "usage 缺失的回复按字符估算",
        "recent": recent[-30:],
    }


# ---------------------------------------------------------------------------
# 压缩记录与原文归档
# ---------------------------------------------------------------------------


def compaction_out(row: Compaction) -> dict[str, Any]:
    try:
        archives = json.loads(row.archives or "[]")
    except Exception:  # noqa: BLE001
        archives = []
    return {
        "id": row.id,
        "kind": row.kind,
        "count": row.count,
        "tokens_before": row.tokens_before,
        "tokens_after": row.tokens_after,
        "tokens_saved": row.tokens_saved,
        "summary": row.summary,
        "archives": archives if isinstance(archives, list) else [],
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


async def list_compactions(db: AsyncSession, session_id: str, limit: int = 20) -> list[dict[str, Any]]:
    rows = (
        await db.execute(
            select(Compaction)
            .where(Compaction.session_id == session_id)
            .order_by(Compaction.id.desc())
            .limit(limit)
        )
    ).scalars().all()
    return [compaction_out(r) for r in rows]


async def archive_tool_output(
    session_id: str,
    *,
    message_id: int = 0,
    call_id: str = "",
    tool: str = "",
    label: str = "",
    content: str = "",
) -> dict[str, Any] | None:
    if not content:
        return None
    text = content if len(content) <= 300_000 else content[:300_000] + "\n…（原文过长，已截断存档）"
    async with SessionLocal() as db:
        row = ToolArchive(
            session_id=session_id,
            message_id=int(message_id or 0),
            call_id=str(call_id or ""),
            tool=str(tool or "")[:60],
            label=str(label or tool or "工具输出")[:200],
            content=text,
            chars=len(text),
        )
        db.add(row)
        await db.commit()
        await db.refresh(row)
        return {"id": row.id, "tool": row.tool, "label": row.label, "chars": row.chars, "created_at": row.created_at.isoformat() if row.created_at else None}


async def get_archive(archive_id: str) -> dict[str, Any] | None:
    async with SessionLocal() as db:
        row = await db.get(ToolArchive, archive_id)
        if row is None:
            return None
        return {
            "id": row.id,
            "session_id": row.session_id,
            "message_id": row.message_id,
            "call_id": row.call_id,
            "tool": row.tool,
            "label": row.label,
            "chars": row.chars,
            "content": row.content,
            "created_at": row.created_at.isoformat() if row.created_at else None,
        }


async def record_compaction(
    session_id: str,
    *,
    kind: str,
    count: int,
    tokens_before: int,
    tokens_after: int,
    summary: str,
    archives: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    saved = max(0, int(tokens_before) - int(tokens_after))
    async with SessionLocal() as db:
        row = Compaction(
            session_id=session_id,
            kind=kind,
            count=int(count),
            tokens_before=int(tokens_before),
            tokens_after=int(tokens_after),
            tokens_saved=saved,
            summary=summary[:2000],
            archives=json.dumps(archives or [], ensure_ascii=False),
        )
        db.add(row)
        await db.commit()
        await db.refresh(row)
        return compaction_out(row)


# ---------------------------------------------------------------------------
# 批准记忆（仅当前会话、仅低风险操作）与联网域名记录
# ---------------------------------------------------------------------------


async def remembered_approvals(session_id: str) -> list[str]:
    if not session_id:
        return []
    async with SessionLocal() as db:
        raw = await kv_get(db, f"{KEY_APPROVAL_PREFIX}{session_id}", "[]")
    val = loads(raw, [])
    return [str(x) for x in val] if isinstance(val, list) else []


async def is_remembered(session_id: str, key: str) -> bool:
    if not session_id or not key:
        return False
    return key in await remembered_approvals(session_id)


async def remember_approval(session_id: str, key: str) -> list[str]:
    if not session_id or not key:
        return []
    items = await remembered_approvals(session_id)
    if key not in items:
        items.append(key)
    async with SessionLocal() as db:
        await kv_set(db, f"{KEY_APPROVAL_PREFIX}{session_id}", json.dumps(items, ensure_ascii=False))
    return items


async def clear_remembered(session_id: str) -> None:
    if not session_id:
        return
    async with SessionLocal() as db:
        await kv_set(db, f"{KEY_APPROVAL_PREFIX}{session_id}", "[]")


async def host_approved(session_id: str, host: str) -> bool:
    if not session_id or not host:
        return False
    async with SessionLocal() as db:
        raw = await kv_get(db, f"{KEY_NET_HOSTS_PREFIX}{session_id}", "[]")
    val = loads(raw, [])
    return host.lower() in [str(x).lower() for x in val] if isinstance(val, list) else False


async def approve_host(session_id: str, host: str) -> None:
    if not session_id or not host:
        return
    async with SessionLocal() as db:
        raw = await kv_get(db, f"{KEY_NET_HOSTS_PREFIX}{session_id}", "[]")
        val = loads(raw, [])
        if not isinstance(val, list):
            val = []
        if host.lower() not in [str(x).lower() for x in val]:
            val.append(host.lower())
        await kv_set(db, f"{KEY_NET_HOSTS_PREFIX}{session_id}", json.dumps(val[-50:], ensure_ascii=False))


__all__ = [
    "DEFAULT_GOV",
    "WARN_PCT",
    "DANGER_PCT",
    "analyze_complexity",
    "archive_tool_output",
    "auto_window",
    "clear_remembered",
    "compaction_out",
    "current_factor",
    "duration_samples",
    "estimate_step_seconds",
    "estimate_tokens",
    "fmt_seconds_range",
    "fmt_tokens",
    "get_archive",
    "get_budget",
    "get_gov_config",
    "host_approved",
    "is_remembered",
    "list_compactions",
    "record_compaction",
    "record_plan_sample",
    "refresh_factor",
    "remember_approval",
    "remembered_approvals",
    "resolve_window",
    "save_gov_config",
    "session_usage",
    "set_budget",
    "approve_host",
]
