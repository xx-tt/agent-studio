"""分层感知路由（M4）：接口优先、视觉兜底。

给一个「问题 / 步骤」，按规则排出候选通道链（os / uia / browser / local_model / vlm），
逐级探测，**首个拿到有效证据的通道即返回**；只有接口（os / uia / browser）都拿不到证据，
才走本地小模型或 VLM（VLM 一次 5–12 秒，尽量不调）。每次决策记入日志：
选了哪个通道、试了哪些、各自耗时、是否降级、有没有真的调 VLM。

设计要点：
- 采集全部复用现有实现（core.verifier 的 _collect_titles / _collect_ui_nodes / _collect_url / _grab），不另写一套；
- sources 全部可选注入，注入了就只用注入的（不触发真实采集），方便离线单测；
- 单步异常收成该步 ok=False + note，继续下一通道；最外层再兜一层，绝不外抛；
- 本模块只做「感知（拿证据）」，不做执行、不弹高风险审批、不写审计。
"""

from __future__ import annotations

import asyncio
import inspect
import re
import tempfile
import time
import uuid
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

# ---------------------------------------------------------------------------
# 数据结构
# ---------------------------------------------------------------------------


class RouteStep(BaseModel):
    """一次通道探测的结果。"""

    channel: str  # os | uia | browser | local_model | vlm
    ok: bool
    elapsed_ms: int = 0
    note: str = ""  # 失败/跳过原因，如「uia: 元素树为空」「用户拒绝保存截图」


class RouteDecision(BaseModel):
    """一次感知路由的完整决策（给模型/评测/排查用）。"""

    question: str = ""
    channel: str  # 最终生效通道；全失败 = "none"
    reason: str = ""  # 为什么选它：主通道命中 / 降级说明
    candidates: list[str] = Field(default_factory=list)  # 候选链
    tried: list[RouteStep] = Field(default_factory=list)
    degraded: bool = False  # 最终通道 != 候选链第一个
    vlm_called: bool = False  # 是否真的执行了 vlm 探测
    evidence: dict[str, Any] = Field(default_factory=dict)  # {"kind", "summary", "data"}
    elapsed_ms: int = 0


# ---------------------------------------------------------------------------
# 关键词与选链（纯函数）
# ---------------------------------------------------------------------------

_STOPWORDS = frozenset(
    {
        "是否",
        "已经",
        "确认",
        "当前",
        "现在",
        "需要",
        "一下",
        "什么",
        "哪里",
        "帮我",
        "请",
        "的",
        "了",
        "在",
        "吗",
        "有没有",
    }
)
_TOKEN_RE = re.compile(r"[a-z0-9]{2,}|[\u4e00-\u9fff]+")

# 选链规则：按顺序匹配，先命中先用。(类别标签, 关键词, 候选链, 选链说明)
_CHAIN_RULES: tuple[tuple[str, tuple[str, ...], tuple[str, ...], str], ...] = (
    (
        "表情类",
        (
            "表情",
            "情绪",
            "心情",
            "人脸",
            "开心",
            "生气",
            "难过",
            "悲伤",
            "惊讶",
            "害怕",
            "厌恶",
            "中性",
        ),
        ("local_model", "vlm"),
        "先跑本地表情小模型（离线、快），检测不到人脸再 VLM",
    ),
    (
        "浏览器类",
        (
            "浏览器",
            "网页",
            "网址",
            "页面",
            "url",
            "标签页",
            "http",
            "github",
            "站点",
            "网站",
            "登录页",
            "地址栏",
        ),
        ("browser", "uia", "vlm"),
        "先查浏览器地址（接口），拿不到再 UIA，最后才 VLM",
    ),
    (
        "视觉类",
        (
            "画面",
            "截图",
            "长什么样",
            "看起来",
            "颜色",
            "图标",
            "弹窗",
            "报错",
            "写了什么",
            "显示什么",
            "上面写",
            "图上",
        ),
        ("uia", "vlm"),
        "先读 UIA 元素树，拿不到再 VLM",
    ),
)
_DEFAULT_CHAIN = ("os", "uia", "vlm")


def extract_keywords(text: str) -> list[str]:
    """英文/数字词（≥2 字符、小写）+ 中文 2-gram；丢弃停用词；按出现顺序去重。"""
    low = str(text or "").lower()
    out: list[str] = []
    seen: set[str] = set()
    for tok in _TOKEN_RE.findall(low):
        if tok[0].isascii():
            parts = [tok]
        else:
            parts = [tok[i : i + 2] for i in range(max(0, len(tok) - 1))]
        for part in parts:
            if len(part) < 2 or part in _STOPWORDS or part in seen:
                continue
            seen.add(part)
            out.append(part)
    return out


def plan_channels(
    question: str,
    *,
    step_text: str = "",
    window: str = "",
    allow_vlm: bool = True,
) -> tuple[list[str], str]:
    """选链：返回 (候选通道链, 选链理由)。纯函数，不做任何采集。"""
    low = f"{question or ''} {step_text or ''}".lower()
    raw = list(_DEFAULT_CHAIN)
    w = str(window or "").strip()
    reason = "未命中专门关键词，按默认顺序：先查窗口标题/进程（os 接口），拿不到再读 UIA 元素树，最后才 VLM"
    if w:
        reason = (
            f"未命中专门关键词，按默认顺序（已指定窗口「{w[:40]}」）：先查窗口（os 接口），"
            "拿不到再读 UIA 元素树，最后才 VLM"
        )
    for label, keywords, chain, desc in _CHAIN_RULES:
        hit = next((k for k in keywords if k in low), "")
        if hit:
            raw = list(chain)
            reason = f"命中{label}关键词（{hit}）：{desc}"
            break

    chain = list(raw)
    notes: list[str] = []
    if not allow_vlm and "vlm" in chain:
        chain = [c for c in chain if c != "vlm"]
        notes.append("未允许 VLM，已从候选链去掉 vlm")
    if not chain:
        chain = ["none"]
        notes.append("候选通道为空，结果为 none")
    if notes:
        reason = reason + "；" + "；".join(notes)
    return chain, reason


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------


def _src(sources: Any, key: str):
    """取注入的采集函数；未提供或不可调用返回 None（退回真实采集）。"""
    if isinstance(sources, dict):
        fn = sources.get(key)
        if callable(fn):
            return fn
    return None


def _exc_note(channel: str, exc: BaseException) -> str:
    """异常收成 note（通道 + 异常类型 + 摘要，≤80 字）。"""
    return f"{channel}: {type(exc).__name__}: {str(exc)[:40]}"[:80]


async def _take_screenshot(sources: Any, *, synthetic_if: bool = False):
    """截屏：优先注入的 grab_screen；注入了下游探测（emotion/vlm）时给一张占位图避免触发真实截屏；否则真实截屏。"""
    fn = _src(sources, "grab_screen")
    if fn is not None:
        img = await asyncio.to_thread(fn)
        if img is None:
            raise ValueError("截屏结果为空")
        return img
    if synthetic_if:
        from PIL import Image

        return await asyncio.to_thread(lambda: Image.new("RGB", (64, 36), (240, 240, 240)))
    from app.core import verifier

    return await asyncio.to_thread(verifier._grab, None)


async def _maybe_retry(probe, *, wait: float, real: bool):
    """对「取窗口 / 取标题」做短轮询重试：每 0.3s 一次，最多到 min(timeout, 1s)。

    仅真实采集时启用（注入源是确定性的，重试无意义）；不是全局超时，不会掐掉后面的通道。
    """
    deadline = time.monotonic() + max(0.0, min(float(wait or 0.0), 1.0))
    while True:
        ok, ev, note = await probe()
        if ok or not real or time.monotonic() >= deadline:
            return ok, ev, note
        await asyncio.sleep(min(0.3, max(0.0, deadline - time.monotonic())))


# ---------------------------------------------------------------------------
# 各通道探测：返回 (ok, evidence, note)
# ---------------------------------------------------------------------------


async def _probe_os(keywords: list[str], window: str, sources: Any) -> tuple[bool, dict[str, Any], str]:
    """os 通道：看可见顶层窗口的标题 / 进程名。"""
    from app.core import verifier

    items = await asyncio.to_thread(verifier._collect_titles, sources)
    visible = [it for it in items if it.get("visible", True)]
    titles = [(it.get("title") or "").strip() for it in visible]
    titles = [t for t in titles if t]
    nw = str(window or "").strip().lower()
    matched = ""
    ok = False
    if nw:
        for it in visible:
            t = (it.get("title") or "").strip()
            p = (it.get("process") or "").strip()
            if nw in t.lower() or nw in p.lower():
                matched = t or p
                ok = True
                break
    elif keywords:
        for it in visible:
            t = (it.get("title") or "").strip()
            p = (it.get("process") or "").strip()
            low = f"{t} {p}".lower()
            if any(k in low for k in keywords):
                matched = t or p
                ok = True
                break
    else:
        ok = bool(visible)
        matched = ""

    sample = "；".join(t or "(无标题)" for t in titles[:3]) or "无"
    if ok:
        summary = f"可见窗口 {len(visible)} 个：{sample}"
        if matched:
            summary += f"；命中「{matched[:60]}」"
        ev = {
            "kind": "windows",
            "summary": summary[:400],
            "data": {"titles": titles[:5], "matched": matched[:120]},
        }
        return True, ev, ""
    if nw:
        note = f"os: 没有标题或进程含「{str(window).strip()[:40]}」的窗口（可见 {len(visible)} 个）"
    elif keywords:
        note = f"os: {len(visible)} 个可见窗口的标题/进程都未命中关键词"
    else:
        note = "os: 没有任何可见窗口"
    return False, {}, note[:80]


async def _probe_uia(keywords: list[str], window: str, sources: Any) -> tuple[bool, dict[str, Any], str]:
    """uia 通道：目标窗口的 UIA 元素树（name + value）。"""
    from app.core import verifier

    info = await asyncio.to_thread(verifier._collect_ui_nodes, sources, window)
    err = str(info.get("error") or "")
    win_title = str(info.get("window") or window or "")
    if err:
        return False, {}, f"uia: {err[:72]}"
    nodes = info.get("nodes") or []
    if not nodes:
        return False, {}, "uia: 元素树为空"
    matched = ""
    if keywords:
        for n in nodes:
            name = n.get("name") or ""
            if name and any(k in name.lower() for k in keywords):
                matched = name
                break
        if not matched:
            for n in nodes:
                val = n.get("value") or ""
                if val and any(k in val.lower() for k in keywords):
                    matched = val[:120]
                    break
        if not matched:
            return False, {}, f"uia: {len(nodes)} 个元素均未命中关键词"[:80]
    summary = f"窗口「{win_title[:40]}」{len(nodes)} 个元素"
    if matched:
        summary += f"，命中「{matched[:60]}」"
    ev = {
        "kind": "ui_nodes",
        "summary": summary[:400],
        "data": {"window": win_title[:80], "node_count": len(nodes), "matched": matched[:120]},
    }
    return True, ev, ""


async def _probe_browser(window: str, sources: Any) -> tuple[bool, dict[str, Any], str]:
    """browser 通道：无头 page.url 或可见浏览器地址栏 URL。"""
    from app.core import verifier

    info = await verifier._collect_url(sources, window)
    url = str(info.get("url") or "").strip()
    if not url:
        tried = "；".join(str(t) for t in (info.get("tried") or [])[:2])
        note = "browser: 未拿到地址" + (f"（{tried}）" if tried else "")
        return False, {}, note[:80]
    source = str(info.get("source") or "")
    ev = {"kind": "url", "summary": url[:300], "data": {"url": url[:500], "source": source}}
    return True, ev, ""


async def _probe_local_model(sources: Any) -> tuple[bool, dict[str, Any], str]:
    """local_model 通道：截屏 → 临时 png（不落工作区，finally 删）→ 本地表情小模型。"""
    injected = _src(sources, "emotion")
    path: Path | None = None
    try:
        img = await _take_screenshot(sources, synthetic_if=injected is not None)
        path = Path(tempfile.gettempdir()) / f"agent_perceive_{uuid.uuid4().hex[:10]}.png"
        await asyncio.to_thread(img.save, str(path))
        if injected is not None:
            res = injected(str(path))
            if inspect.isawaitable(res):
                res = await res
        else:
            from app.core import vision_emotion

            res = await asyncio.to_thread(vision_emotion.analyze_image, str(path))
        res = res if isinstance(res, dict) else {}
        faces = [f for f in (res.get("faces") or []) if isinstance(f, dict)]
        try:
            count = int(res.get("count") or 0)
        except (TypeError, ValueError):
            count = len(faces)
        if count <= 0:
            summary0 = str(res.get("summary") or "未检测到人脸")
            return False, {}, f"local_model: {summary0[:67]}"
        summary = str(res.get("summary") or "").strip()
        if not summary:
            bits = [
                f"{f.get('emotion_cn') or f.get('emotion') or '?'}({f.get('confidence')})" for f in faces[:3]
            ]
            summary = f"检测到 {count} 张人脸：" + "、".join(bits)
        ev = {"kind": "emotion", "summary": summary[:300], "data": {"count": count, "faces": faces[:3]}}
        return True, ev, ""
    finally:
        if path is not None:
            try:
                path.unlink(missing_ok=True)
            except Exception:  # noqa: BLE001
                pass


async def _probe_vlm(question: str, sources: Any) -> tuple[bool, dict[str, Any], str, bool]:
    """vlm 通道：截屏存 workspace/.agent/perception/ →（有 ctx 先按 desktop_screenshot 口径审批）→ describe_image。

    返回 (ok, evidence, note, vlm_called)。
    """
    from app.core.config import settings

    injected = _src(sources, "vlm")
    try:
        img = await _take_screenshot(sources, synthetic_if=injected is not None)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        dest = settings.workspace_dir / ".agent" / "perception" / f"perceive-{stamp}.png"

        def _save() -> None:
            dest.parent.mkdir(parents=True, exist_ok=True)
            img.save(str(dest))

        await asyncio.to_thread(_save)
    except Exception as exc:  # noqa: BLE001
        return False, {}, _exc_note("vlm", exc), False

    from app.core.context import current_ctx

    ctx = current_ctx()
    if ctx is not None:
        dec = await ctx.ask(
            "desktop_screenshot",
            "保存桌面截图",
            f"Agent 想截取当前屏幕并保存到工作区 .agent/perception/{dest.name}（感知路由 VLM 兜底）",
            payload={
                "permission": "截取并保存屏幕画面到工作区",
                "method": "desktop_screenshot",
                "how": f"保存到 .agent/perception/{dest.name}",
                "risk": "low",
            },
            risk="low",
            remember_key="desktop_screenshot",
        )
        if not isinstance(dec, dict) or dec.get("decision") != "approve":
            try:
                dest.unlink(missing_ok=True)
            except Exception:  # noqa: BLE001
                pass
            return False, {}, "用户拒绝保存截图", False

    if injected is not None:
        res = injected(question, str(dest))
        if inspect.isawaitable(res):
            res = await res
        ok = False
        summary = ""
        data: dict[str, Any] = {}
        if isinstance(res, (tuple, list)) and len(res) >= 3:
            ok = bool(res[0])
            summary = str(res[1] or "")
            data = res[2] if isinstance(res[2], dict) else {}
        elif isinstance(res, dict):
            ok = bool(res.get("ok"))
            summary = str(res.get("summary") or res.get("description") or "")
            data = res
        if not ok or not summary.strip():
            return False, {}, f"vlm: {str(summary or '未返回描述')[:76]}", True
        description = str(data.get("description") or summary)[:800]
        ev = {
            "kind": "vlm_text",
            "summary": summary.strip()[:300],
            "data": {"description": description, "path": str(dest)},
        }
        return True, ev, "", True

    from app.core.vision import describe_image

    res = await describe_image(dest, prompt=question, max_chars=800)
    res = res if isinstance(res, dict) else {}
    desc = str(res.get("description") or "").strip()
    if res.get("available") is True and desc:
        ev = {
            "kind": "vlm_text",
            "summary": desc[:300],
            "data": {"description": desc[:800], "path": str(dest)},
        }
        return True, ev, "", True
    reason = str(res.get("reason") or "视觉模型未返回描述")
    return False, {}, f"vlm: {reason[:76]}", True


# ---------------------------------------------------------------------------
# 决策日志
# ---------------------------------------------------------------------------

_LOG: deque[dict[str, Any]] = deque(maxlen=100)


def _append_log(decision: RouteDecision) -> None:
    _LOG.append(
        {
            "ts": datetime.now().isoformat(timespec="seconds"),
            "question": (decision.question or "")[:60],
            "channel": decision.channel,
            "candidates": list(decision.candidates),
            "degraded": bool(decision.degraded),
            "vlm_called": bool(decision.vlm_called),
            "elapsed_ms": int(decision.elapsed_ms),
            "tried": [
                {"channel": s.channel, "ok": bool(s.ok), "elapsed_ms": int(s.elapsed_ms)}
                for s in decision.tried
            ],
        }
    )


def get_log(limit: int = 20) -> list[dict[str, Any]]:
    """最近 N 条决策日志（旧→新）。"""
    try:
        n = int(limit)
    except (TypeError, ValueError):
        n = 20
    if n <= 0:
        return []
    items = list(_LOG)[-n:]
    return [
        {
            **it,
            "candidates": list(it.get("candidates") or []),
            "tried": [dict(t) for t in (it.get("tried") or [])],
        }
        for it in items
    ]


def clear_log() -> None:
    _LOG.clear()


# ---------------------------------------------------------------------------
# 对外入口
# ---------------------------------------------------------------------------


async def perceive(
    question: str,
    *,
    step_text: str = "",
    window: str = "",
    allow_vlm: bool = True,
    timeout: float = 1.0,
    sources: dict | None = None,
) -> RouteDecision:
    """按候选链逐级探测，首个拿到有效证据的通道即返回；全失败 channel="none"；任何异常都不外抛。"""
    t0 = time.monotonic()
    q = str(question or "").strip()
    vlm_injected = _src(sources, "vlm") is not None
    chain, why = plan_channels(q, step_text=step_text, window=window, allow_vlm=allow_vlm or vlm_injected)
    keywords = extract_keywords(f"{q} {step_text or ''}")

    tried: list[RouteStep] = []
    vlm_called = False
    final_channel = "none"
    evidence: dict[str, Any] = {"kind": "", "summary": "所有候选通道都未拿到证据", "data": {}}
    reason = ""

    try:
        for ch in chain:
            if ch == "none":
                continue
            t1 = time.monotonic()
            note = ""
            ev: dict[str, Any] | None = None
            ok = False
            try:
                if ch == "os":
                    probe = lambda: _probe_os(keywords, window, sources)  # noqa: E731
                    ok, ev, note = await _maybe_retry(probe, wait=timeout, real=_src(sources, "titles") is None)
                elif ch == "uia":
                    probe = lambda: _probe_uia(keywords, window, sources)  # noqa: E731
                    ok, ev, note = await _maybe_retry(probe, wait=timeout, real=_src(sources, "ui_nodes") is None)
                elif ch == "browser":
                    ok, ev, note = await _probe_browser(window, sources)
                elif ch == "local_model":
                    ok, ev, note = await _probe_local_model(sources)
                elif ch == "vlm":
                    ok, ev, note, called = await _probe_vlm(q, sources)
                    vlm_called = vlm_called or called
                else:
                    ok, note = False, f"未知通道 {ch}"
            except Exception as exc:  # noqa: BLE001 —— 单步异常只收成该步失败，继续下一通道
                ok, ev = False, None
                note = _exc_note(ch, exc)
                if ch == "vlm":
                    # 能抛到这里的 vlm 异常发生在真正调用模型时（截图/审批失败在 _probe_vlm 内部已收成 called=False）
                    vlm_called = True
            step_ms = int((time.monotonic() - t1) * 1000)
            tried.append(
                RouteStep(channel=ch, ok=bool(ok), elapsed_ms=step_ms, note="" if ok else (note or "未拿到证据")[:120])
            )
            if ok:
                final_ev = dict(ev or {})
                final_ev.setdefault("kind", "")
                final_ev.setdefault("summary", "")
                final_ev.setdefault("data", {})
                if len(tried) == 1:
                    reason = f"主通道 {ch} 命中（{why}）"
                else:
                    fails = "；".join(f"{s.channel}：{s.note or '未拿到证据'}" for s in tried[:-1])
                    reason = f"降级到 {ch}：前序通道未拿到证据（{fails}）"
                final_channel = ch
                evidence = final_ev
                break

        if final_channel == "none":
            if tried:
                detail = "；".join(f"{s.channel}：{s.note or '未拿到证据'}" for s in tried)
                reason = f"所有候选通道都未拿到证据（{detail}）"
            else:
                reason = "候选链为空（没有可用通道）"
    except Exception as exc:  # noqa: BLE001 —— 最外层兜底：绝不外抛
        final_channel = "none"
        evidence = {"kind": "", "summary": "所有候选通道都未拿到证据", "data": {}}
        reason = f"感知路由异常（{type(exc).__name__}: {str(exc)[:60]}）"

    degraded = bool(final_channel != chain[0]) if chain else True
    decision = RouteDecision(
        question=q[:500],
        channel=final_channel,
        reason=str(reason or "")[:600],
        candidates=list(chain),
        tried=tried,
        degraded=degraded,
        vlm_called=bool(vlm_called),
        evidence=evidence,
        elapsed_ms=int((time.monotonic() - t0) * 1000),
    )
    _append_log(decision)
    return decision


__all__ = [
    "RouteDecision",
    "RouteStep",
    "clear_log",
    "extract_keywords",
    "get_log",
    "perceive",
    "plan_channels",
]
