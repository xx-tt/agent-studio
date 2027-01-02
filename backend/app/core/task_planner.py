"""桌面任务规划器（M2）：把自然语言目标规划成可校验的结构化步骤。

定位：纯模块（解析函数不碰网络，模型调用走可注入的 invoke），供后续验证器 / 评测脚本直接调用；
与对话里的计划卡片工具（tools/plan_tools.py 的 plan_task / update_plan）互不依赖、不互相替换。

内存约定：
- 每一步包含 text（可执行动作）、tool（可用工具名或空串）、verify（可判定的完成判据）；
- 任何模型/网络/解析异常都不外抛，统一退回单步兜底 fallback_plan。
"""

from __future__ import annotations

import inspect
import json
import re
from typing import TYPE_CHECKING, Any, Awaitable, Callable, Literal

from pydantic import BaseModel, Field

if TYPE_CHECKING:  # 仅类型标注用，避免离线解析时强依赖网关
    from app.llm.gateway import ChatTarget

VerifyKind = Literal["window_title_contains", "url_contains", "ui_contains", "screenshot_changed", "none"]
_VERIFY_KINDS = frozenset({"window_title_contains", "url_contains", "ui_contains", "screenshot_changed", "none"})
_MAX_TEXT = 200
_MAX_STEPS_HARD = 15
_DEFAULT_MAX_STEPS = 10


class StepVerify(BaseModel):
    """一步做完后的判定方式。"""

    kind: VerifyKind = "none"
    value: str = ""  # 前三种为匹配串；screenshot_changed / none 可空
    desc: str = ""  # 人读说明，可空
    # ui_contains 等判据限定的目标窗口（标题/进程关键字）；空串表示不指定（ui_contains 不带时只查任意一个窗口）
    window: str = ""


class PlannedStep(BaseModel):
    """一个可执行的步骤。"""

    text: str = Field(min_length=1, max_length=_MAX_TEXT)  # 1..200 字
    tool: str = ""  # 必须是 available_tools 里的工具名，或空串
    verify: StepVerify = Field(default_factory=StepVerify)
    # 可选的确定性工具参数（如 app_launch 的 {"target": "notepad"}）；拿不准就留空，执行时再生成
    args: dict[str, Any] = Field(default_factory=dict)


class TaskPlan(BaseModel):
    """一份完整规划。"""

    goal: str = ""
    steps: list[PlannedStep] = Field(default_factory=list, min_length=1, max_length=_MAX_STEPS_HARD)
    source: Literal["llm", "fallback"] = "llm"
    warnings: list[str] = Field(default_factory=list)
    # revise_plan 时写 {"failed_index": int, "observation": str}
    revision: dict | None = None


# ---------------------------------------------------------------------------
# JSON 抽取与解析（纯函数）
# ---------------------------------------------------------------------------

_FENCE_RE = re.compile(r"```(?:json|JSON)?\s*(.*?)```", re.S)


def _extract_json(text: str) -> Any:
    """从模型文本里抽出 JSON 目标（dict 或 list）；兼容围栏与前后废话。"""
    s = (text or "").strip()
    if not s:
        raise ValueError("模型输出为空，无法解析规划 JSON")

    # 1) 整段 / 代码围栏整块
    blocks: list[str] = [m.group(1).strip() for m in _FENCE_RE.finditer(s)]
    blocks.append(s)
    for block in blocks:
        if not block:
            continue
        try:
            obj = json.loads(block)
        except ValueError:
            continue
        if isinstance(obj, (dict, list)):
            return obj

    # 2) 前后夹说明文字：从每个 '{' / '[' 起用 raw_decode 尝试（会正确跳过字符串内的括号）
    decoder = json.JSONDecoder()
    for i, ch in enumerate(s):
        if ch not in "{[":
            continue
        try:
            obj, _end = decoder.raw_decode(s[i:])
        except ValueError:
            continue
        if isinstance(obj, (dict, list)):
            return obj
    raise ValueError("未能从模型输出中解析出 JSON 对象或数组")


def _normalize_verify(raw: Any) -> StepVerify:
    """把各种写法的 verify 归一为 StepVerify。"""
    if raw is None:
        return StepVerify()
    if isinstance(raw, StepVerify):
        return raw
    if isinstance(raw, str):
        return StepVerify(kind="none", desc=raw.strip())
    if isinstance(raw, dict):
        kind = str(raw.get("kind") or "none").strip()
        if kind not in _VERIFY_KINDS:
            kind = "none"
        value = str(raw.get("value") or "").strip()
        desc = str(raw.get("desc") or "").strip()
        window = str(raw.get("window") or raw.get("app") or "").strip()[:60]
        return StepVerify(kind=kind, value=value, desc=desc, window=window)  # type: ignore[arg-type]
    return StepVerify(kind="none", desc=str(raw).strip())


def _clamp_limit(max_steps: int | None) -> int:
    try:
        n = int(max_steps) if max_steps is not None else _DEFAULT_MAX_STEPS
    except (TypeError, ValueError):
        n = _DEFAULT_MAX_STEPS
    return max(1, min(n, _MAX_STEPS_HARD))


def parse_plan(text: str, available_tools: list[str], goal: str = "", max_steps: int = 10) -> TaskPlan:
    """解析模型输出的规划 JSON 为 TaskPlan（纯函数）。

    - 兼容 ```json 围栏、前后说明文字、顶层直接是数组（当 steps）；
    - tool 不在 available_tools → 置空并记 warning；
    - verify.kind 非法/缺失 → none；verify 为字符串 → StepVerify(kind="none", desc=字符串)；
    - text 为空/全空白的步骤丢弃；steps 为空或解析不出 JSON → 抛 ValueError；
    - 超过 max_steps → 截断并记 warning。
    """
    data = _extract_json(text)
    warnings: list[str] = []
    plan_goal = (goal or "").strip()

    if isinstance(data, list):
        raw_steps: Any = data
    elif isinstance(data, dict):
        raw_steps = data.get("steps")
        if not plan_goal:
            plan_goal = str(data.get("goal") or "").strip()
    else:  # pragma: no cover - _extract_json 只返回 dict/list
        raw_steps = None
    if not isinstance(raw_steps, list):
        raise ValueError("规划 JSON 缺少 steps 数组")

    allowed = {str(t) for t in (available_tools or [])}
    steps: list[PlannedStep] = []
    for item in raw_steps:
        raw_args: Any = None
        if isinstance(item, str):
            raw_text, raw_tool, raw_verify = item, "", None
        elif isinstance(item, dict):
            raw_text = item.get("text") or item.get("action") or item.get("step") or ""
            raw_tool = item.get("tool") or ""
            raw_verify = item.get("verify")
            raw_args = item.get("args")
        else:
            continue
        t = str(raw_text).strip()
        if not t:
            continue
        t = t[:_MAX_TEXT]
        tool = str(raw_tool).strip()
        if tool and tool not in allowed:
            warnings.append(f"工具 {tool} 不在可用列表，已置空")
            tool = ""
        step_args = raw_args if isinstance(raw_args, dict) else {}
        steps.append(PlannedStep(text=t, tool=tool, verify=_normalize_verify(raw_verify), args=step_args))

    if not steps:
        raise ValueError("规划结果没有任何有效步骤")

    limit = _clamp_limit(max_steps)
    if len(steps) > limit:
        steps = steps[:limit]
        warnings.append(f"步骤超过 {limit} 步，已截断")

    return TaskPlan(goal=plan_goal, steps=steps, source="llm", warnings=warnings)


def fallback_plan(goal: str) -> TaskPlan:
    """单步兜底：模型规划不可用时按「直接完成任务」走一步。"""
    g = (goal or "").strip() or "（未提供任务目标）"
    text = f"直接完成任务：{g}"[:_MAX_TEXT]
    return TaskPlan(
        goal=g,
        steps=[
            PlannedStep(
                text=text,
                tool="",
                verify=StepVerify(kind="none", desc="模型规划不可用，按单步执行"),
            )
        ],
        source="fallback",
    )


# ---------------------------------------------------------------------------
# Prompt 与模型调用
# ---------------------------------------------------------------------------

PLAN_SYSTEM = """你是桌面任务规划器。把用户任务拆成可执行、可验证的步骤，只输出一个 JSON 对象：{"goal": "...", "steps": [...]}，不要任何 markdown 说明、代码围栏或多余文字。

每个步骤（steps 数组元素）的字段：
- text：一个可执行的具体动作（中文，动词开头，不超过 60 字）
- tool：只能取「可用工具」清单里的工具名；不需要工具或不确定时留空字符串
- args：可选对象；确定性步骤（如 app_launch 的 target / url / wait_seconds）尽量直接给出 args，拿不准的留空
- verify：该步执行后如何判定生效，形如 {"kind": "...", "value": "...", "window": "...", "desc": "..."}
  · kind 只能是 window_title_contains（窗口标题包含 value）/ url_contains（地址包含 value）/ ui_contains（窗口界面元素或输入框文本里出现 value）/ screenshot_changed（画面变化，value 留空）/ none
  · ui_contains 必须带 window：填目标窗口的标题或进程关键字（如 Notepad、画图、计算器、Edge）；不带 window 只会检查任意一个窗口，几乎必然判失败
  · url_contains：查无头浏览器当前页时不带 window；查桌面浏览器地址栏时带 window（如 Edge）
  · 用 browser_*（无头浏览器）的步骤，verify 只能用 url_contains（页面地址含 value，如 example.com）或 screenshot_changed / none；不要用 ui_contains / window_title_contains（它们查的是桌面窗口，看不到无头页面）
  · 本机常见窗口标题：记事本是「无标题 - Notepad」（英文 Notepad，不是「记事本」），画图是「无标题 - 画图」，计算器是「计算器」；窗口标题判据的 value 要写实际会出现的字样
  · 桌面键鼠步骤（desktop_input 等）：verify 用带 window 的 ui_contains（value 填输入的文字，window 填 Notepad 等）或 window_title_contains
  · verify 必须可判定：优先 window_title_contains / url_contains / ui_contains；接口判不了才用 screenshot_changed；只有最后一步才允许 none

规则：
1. 用 3–8 步完成，最多 10 步；每步只做一个动作，步骤之间有先后依赖。
2. 优先用接口（启动应用、浏览器、UIA 元素树）完成，不依赖视觉猜测。
3. 明确禁止规划：输入或读取账号密码、付款/下单、游戏内操作、删除用户文件；遇到这类任务只规划一个说明无法执行的步骤。
4. 无头浏览器任务通常 1–2 步即可：browser_open 打开目标网址（verify 用 url_contains）；不要再加 browser_extract / task_verify 去「确认页面文字」。
5. args 必须用工具真实字段名（desktop_window 用 action/app，desktop_ui_tree 用 app，desktop_input 用 action/text/ref/x/y）；拿不准就留空 args，由执行器生成。
6. 只输出 JSON：第一个字符是 {，最后一个是 }。"""

REVISE_SYSTEM = """你是桌面任务重规划器。用户的任务在执行到某一步时失败，请只给出「失败步骤之后」的新的剩余步骤，只输出 JSON（数组，或 {"steps": [...]}），不要任何解释文字或代码围栏。

新步骤字段与规划一致：
- text：一个可执行的具体动作（中文，动词开头，不超过 60 字）
- tool：只能取「可用工具」清单里的工具名，或留空字符串
- args：可选对象；确定性步骤（如 app_launch 的 target / url / wait_seconds）尽量直接给出 args，拿不准的留空
- verify：{"kind": "window_title_contains|url_contains|ui_contains|screenshot_changed|none", "value": "...", "window": "...", "desc": "..."}，必须可判定；ui_contains 必须带 window（记事本用 Notepad、画图用 画图、计算器用 计算器；记事本窗口标题是「无标题 - Notepad」）；browser_*（无头浏览器）步骤只能用 url_contains / screenshot_changed / none，不要用 ui_contains / window_title_contains

要求：结合失败现象调整做法（换工具、换路径或拆小步骤），不要重复已失败的原做法；最多 10 步；禁止规划账号密码、付款下单、游戏内操作、删除用户文件；只输出 JSON。"""

_FALLBACK_MODEL_TEXT = "（模型未返回内容）"


def _tools_catalog(available_tools: list[str] | None) -> str:
    """把可用工具整理成「名字 + 一句用途（截断 80 字）」清单。"""
    lines: list[str] = []
    try:
        from app.tools.base import get_spec
    except Exception:  # noqa: BLE001
        get_spec = None  # type: ignore[assignment]
    for name in available_tools or []:
        nm = str(name).strip()
        if not nm:
            continue
        desc = ""
        if get_spec is not None:
            try:
                spec = get_spec(nm)
            except Exception:  # noqa: BLE001
                spec = None
            if spec is not None:
                desc = " ".join(str(spec.description or "").split())[:80]
        lines.append(f"- {nm}" + (f"：{desc}" if desc else ""))
    return "\n".join(lines) or "- （无可用工具）"


def _plan_user_prompt(goal: str, available_tools: list[str], max_steps: int) -> str:
    n = _clamp_limit(max_steps)
    return (
        f"任务：{goal}\n\n"
        f"可用工具（tool 只能从这里选，或留空）：\n{_tools_catalog(available_tools)}\n\n"
        f"要求：3–8 步（最多 {n} 步），每步给出 text / tool / args（可选）/ verify；只输出 JSON 对象。"
    )


async def _invoke_model(
    invoke: Callable[[str, str], Awaitable[str] | str] | None,
    target: "ChatTarget | None",
    temperature: float,
    system: str,
    user: str,
) -> str:
    if invoke is not None:
        out = invoke(system, user)
        if inspect.isawaitable(out):
            out = await out
        return "" if out is None else str(out)
    if target is None:
        raise ValueError("未提供目标模型（target）或调用器（invoke）")
    from langchain_core.messages import HumanMessage, SystemMessage

    from app.llm.gateway import build_chat_model

    model = build_chat_model(target, temperature=temperature)
    resp = await model.ainvoke([SystemMessage(content=system), HumanMessage(content=user)])
    content = getattr(resp, "content", None)
    if isinstance(content, list):
        parts: list[str] = []
        for chunk in content:
            if isinstance(chunk, dict) and chunk.get("type") == "text":
                parts.append(str(chunk.get("text") or ""))
            elif isinstance(chunk, str):
                parts.append(chunk)
        content = "".join(parts)
    return "" if content is None else str(content)


def _coerce_steps(steps: list[PlannedStep] | list[dict] | list[str]) -> list[PlannedStep]:
    out: list[PlannedStep] = []
    for s in steps or []:
        if isinstance(s, PlannedStep):
            out.append(s)
        elif isinstance(s, dict):
            t = str(s.get("text") or s.get("action") or "").strip()[:_MAX_TEXT]
            if not t:
                continue
            s_args = s.get("args")
            out.append(
                PlannedStep(
                    text=t,
                    tool=str(s.get("tool") or "").strip(),
                    verify=_normalize_verify(s.get("verify")),
                    args=s_args if isinstance(s_args, dict) else {},
                )
            )
        elif isinstance(s, str) and s.strip():
            out.append(PlannedStep(text=s.strip()[:_MAX_TEXT]))
    return out


# ---------------------------------------------------------------------------
# 对外异步接口
# ---------------------------------------------------------------------------


async def plan_task(
    goal: str,
    available_tools: list[str],
    *,
    target: "ChatTarget | None" = None,
    invoke: Callable[[str, str], Awaitable[str] | str] | None = None,
    max_steps: int = 10,
    temperature: float = 0.2,
) -> TaskPlan:
    """规划任务：模型一次规划 → 解析失败重试 1 次 → 仍失败/任何异常则单步兜底，不外抛。"""
    g = (goal or "").strip()
    user = _plan_user_prompt(g, available_tools, max_steps)
    try:
        text = await _invoke_model(invoke, target, temperature, PLAN_SYSTEM, user)
        try:
            return parse_plan(text, available_tools, goal=g, max_steps=max_steps)
        except ValueError as first_err:
            # 第一次解析失败：把错误拼进第二轮 user 让模型修正，只重试 1 次
            retry_user = (
                f"{user}\n\n上一次输出无法解析：{str(first_err)[:200]}\n"
                "请只输出一个合法 JSON 对象（形如 {\"goal\": \"...\", \"steps\": [...]}），"
                "不要代码围栏、不要任何解释文字。"
            )
            text2 = await _invoke_model(invoke, target, temperature, PLAN_SYSTEM, retry_user)
            return parse_plan(text2, available_tools, goal=g, max_steps=max_steps)
    except Exception:  # noqa: BLE001 —— 网络/超时/解析异常统一兜底
        return fallback_plan(g)


async def revise_plan(
    goal: str,
    steps: list[PlannedStep] | list[dict],
    failed_index: int,
    observation: str,
    available_tools: list[str],
    *,
    target: "ChatTarget | None" = None,
    invoke: Callable[[str, str], Awaitable[str] | str] | None = None,
    max_steps: int = 10,
) -> TaskPlan:
    """第 failed_index 步（1-based）失败后重规划：保留前面的步骤，只替换失败步及之后的剩余步骤。"""
    g = (goal or "").strip()
    all_steps = _coerce_steps(steps)
    try:
        idx = int(failed_index)
    except (TypeError, ValueError):
        idx = 1
    idx = max(1, min(idx, max(1, len(all_steps))))
    revision: dict[str, Any] = {"failed_index": idx, "observation": str(observation or "").strip()[:500]}

    if not all_steps:
        fb = fallback_plan(g)
        fb.warnings.append("重规划失败，沿用原计划")
        fb.revision = revision
        return fb

    keep = all_steps[: idx - 1]
    lines = []
    for i, st in enumerate(all_steps, start=1):
        mark = "（失败）" if i == idx else ""
        lines.append(
            f"{i}. {st.text}{mark} | tool={st.tool or '-'} | verify={st.verify.kind}:{st.verify.value}"
        )
    limit = _clamp_limit(max_steps)
    user = (
        f"任务：{g}\n\n"
        f"原计划（共 {len(all_steps)} 步）：\n" + "\n".join(lines) + "\n\n"
        f"第 {idx} 步执行失败，观察到：{revision['observation'] or '（未提供现象）'}\n\n"
        f"可用工具（tool 只能从这里选，或留空）：\n{_tools_catalog(available_tools)}\n\n"
        f"请只输出「第 {idx} 步及之后」的新的剩余步骤（最多 {limit} 步），JSON 数组或 {{\"steps\": [...]}}，"
        "每步含 text / tool / args（可选）/ verify。"
    )

    new_plan: TaskPlan | None = None
    try:
        text = await _invoke_model(invoke, target, 0.2, REVISE_SYSTEM, user)
        new_plan = parse_plan(text, available_tools, goal=g, max_steps=max_steps)
    except Exception:  # noqa: BLE001 —— 解析/网络失败：沿用原计划并写明原因，不外抛
        new_plan = None

    if new_plan is None or not new_plan.steps:
        return TaskPlan(
            goal=g,
            steps=all_steps[:_clamp_limit(max_steps)],
            source="llm",
            warnings=["重规划失败，沿用原计划"],
            revision=revision,
        )

    merged = keep + new_plan.steps
    warnings = list(new_plan.warnings)
    if len(merged) > limit:
        merged = merged[:limit]
        warnings.append(f"步骤超过 {limit} 步，已截断")
    if not merged:  # pragma: no cover - keep 或 new_plan.steps 至少一方非空
        fb = fallback_plan(g)
        fb.warnings.append("重规划失败，沿用原计划")
        fb.revision = revision
        return fb
    return TaskPlan(goal=g, steps=merged, source="llm", warnings=warnings, revision=revision)
