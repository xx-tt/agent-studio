"""执行验证工具 task_verify（M3）：调用 core.verifier 验证一步桌面操作/任务是否真的生效。

只读：不写文件、不动键鼠、不弹审批卡；判据与采集实现都在 core/verifier.py，这里只做参数校验、
信封封装与审计。
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from app.core.context import current_ctx
from app.core.verifier import VerifyResult, verify_condition
from app.core.workspace import audit
from app.tools.base import ToolSpec, register
from app.tools.result import fail, ok

_DEPS_INSTALL = "pip install pywinauto pyautogui pyperclip"


class TaskVerifyArgs(BaseModel):
    kind: Literal["window_title_contains", "url_contains", "ui_contains", "screenshot_changed", "none"] = Field(
        description="判据类型：window_title_contains 可见窗口标题含 value；url_contains 浏览器地址含 value；ui_contains 指定窗口的 UIA 元素名称或 Value（输入框文本）含 value；screenshot_changed 画面相对基线（或相邻采样）变化 ≥1%；none 不判定（按执行成功处理）"
    )
    value: str = Field(
        default="",
        max_length=200,
        description="匹配串（忽略大小写与首尾空白）；window_title_contains / url_contains / ui_contains 必填；screenshot_changed / none 可留空",
    )
    window: str = Field(
        default="",
        max_length=60,
        description="限定判定哪个窗口（标题或进程名关键字）；留空=任意可见窗口（url_contains 留空时默认找浏览器窗口）",
    )
    timeout: float = Field(
        default=1.5,
        ge=0.0,
        le=10.0,
        description="轮询等待的最长时间（秒，0–10）；0=只测一次，>0 时每 0.4 秒重试直到通过或超时",
    )
    baseline: str = Field(
        default="",
        max_length=260,
        description="screenshot_changed 专用：执行前的基线截图路径（工作区相对路径，如 .agent/screenshots/desktop-xxx.png，取自 desktop_screenshot 的 data.path；也可传已存在的绝对路径）",
    )


def _payload(res: VerifyResult) -> dict:
    return {
        "verified": res.verified,
        "kind": res.kind,
        "reason": res.reason,
        "observed": res.observed,
        "channel": res.channel,
        "elapsed_ms": res.elapsed_ms,
    }


async def _tool_task_verify(args: TaskVerifyArgs) -> str:
    ctx = current_ctx()
    if ctx is None:
        return fail("当前不是对话运行环境，任务验证仅在对话中可用", code="no_session")

    res = await verify_condition(
        args.kind,
        args.value,
        window=args.window,
        timeout=args.timeout,
        baseline=args.baseline,
    )
    data = _payload(res)
    head = f"验证通过（{args.kind}）" if res.verified else f"验证未通过（{args.kind}）"
    summary = f"{head}：{res.reason[:120]}"

    await audit(
        ctx.session_id,
        "task_verify",
        "verify",
        f"{args.kind}:{args.value[:80]}",
        ok=res.verified,
        summary=res.reason[:200],
    )

    if res.observed.get("deps_missing"):
        return fail(summary, code="deps_missing", data={**data, "install": _DEPS_INSTALL})
    if res.verified:
        return ok(summary, data)
    return fail(summary, code="verify_failed", data=data)


register(
    ToolSpec(
        name="task_verify",
        display_name="验证执行结果",
        description=(
            "验证一步操作是否真的生效（只读，不动键鼠、不弹审批）：支持判据 kind=window_title_contains"
            "（可见窗口标题含 value，可带 window 限定窗口）、url_contains（当前浏览器地址含 value）、"
            "ui_contains（目标窗口的 UIA 元素名称或 Value（输入框文本）含 value，需 window 指定窗口）、screenshot_changed"
            "（屏幕相对基线截图或相邻采样变化 ≥1%，baseline 传 desktop_screenshot 返回的 data.path）、none。"
            "每一步执行完用它验证是否生效；失败（code=verify_failed）说明这一步没生效，应重试或换做法/重新规划，不要声称已完成。"
            "成功时 data.verified=true，失败时 data.verified=false 且 data.reason / data.observed 给出观测。"
        ),
        category="desktop",
        args_model=TaskVerifyArgs,
        handler=_tool_task_verify,
        default_enabled=True,
        danger=False,
    )
)
