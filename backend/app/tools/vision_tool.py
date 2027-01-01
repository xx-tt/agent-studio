"""本地视觉工具：vision_emotion（人脸表情识别）。

接入说明（毕业设计「视觉感知工具接入」落地）：
- 模型：FER2013 微调的 MobileNetV3-Small（ONNX）+ YuNet 人脸检测，全部离线本地推理，快且不耗 token；
- 与视觉大模型分工：需要「表情/情绪」这类确定性识别时用本工具；需要理解画面语义、界面结构时，
  由输入框附图片自动触发的视觉模型描述（core/vision.describe_image）或 desktop_screenshot 承担；
- 只读：不修改用户文件；save_annotated=true 时把带框标注图存到工作区 .agent/vision/ 并登记为产物。
"""

from __future__ import annotations

import asyncio
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel, Field

from app.core import vision_emotion as emotion
from app.core.artifacts import register_artifact
from app.core.context import current_ctx
from app.core.workspace import WorkspaceError, audit, load_roots, rel_display, resolve_in_roots
from app.tools.base import ToolSpec, register
from app.tools.result import fail, ok


class VisionEmotionArgs(BaseModel):
    image: str = Field(
        description="要识别的图片路径：工作区内相对路径或已授权目录内的绝对路径（png / jpg / jpeg / bmp / webp）"
    )
    save_annotated: bool = Field(
        default=False,
        description="是否保存带人脸框与标签的标注图到工作区 .agent/vision/（默认不保存）",
    )


async def _tool_vision_emotion(args: VisionEmotionArgs) -> str:
    ctx = current_ctx()
    try:
        roots_result = await load_roots()
        roots = roots_result[1]
    except Exception:  # noqa: BLE001
        roots = []
    try:
        target = resolve_in_roots(args.image, roots, must_exist=True)
    except WorkspaceError as exc:
        return fail(str(exc), code="path_denied")
    if not target.is_file():
        return fail(f"不是文件：{args.image}", code="invalid_args")
    if target.suffix.lower() not in emotion.IMAGE_EXTS:
        return fail(
            f"不支持的图片格式：{target.suffix or '（无后缀）'}；支持 {' / '.join(emotion.IMAGE_EXTS)}",
            code="invalid_args",
        )

    status = emotion.model_status()
    if not status["available"]:
        return fail(f"本地表情模型不可用：{status['reason']}", code=status.get("code") or "deps_missing", data=status)

    annotated_path: Path | None = None
    rel_annotated = ""
    if args.save_annotated:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        rel_annotated = f".agent/vision/emotion-{stamp}.png"
        annotated_path = roots[0] / rel_annotated

    try:
        out = await asyncio.to_thread(emotion.analyze_image, target, annotated_path=annotated_path)
    except emotion.EmotionUnavailable as exc:
        return fail(str(exc), code=exc.code)
    except ValueError as exc:
        return fail(str(exc), code="invalid_args")
    except Exception as exc:  # noqa: BLE001
        return fail(f"表情识别失败：{type(exc).__name__}: {str(exc)[:160]}", code="model_error")

    rel = rel_display(target, roots[0]) if roots else target.name
    data: dict = {
        "image": rel,
        "count": out["count"],
        "faces": out["faces"],
        "engine": "local:emotion_mobilenetv3+yunet",
    }
    summary = out["summary"]
    if out.get("annotated") and annotated_path is not None and annotated_path.is_file():
        try:
            art = await register_artifact(ctx.session_id, rel_annotated, "image", title=annotated_path.name) if ctx else None
        except Exception:  # noqa: BLE001
            art = None
        data["annotated"] = rel_annotated
        data["artifact_id"] = (art or {}).get("id", "")
        summary += f"；标注图已保存为 {rel_annotated}"
    if ctx is not None:
        try:
            await audit(ctx.session_id, "vision_emotion", "vision", rel, summary=summary[:200])
        except Exception:  # noqa: BLE001
            pass
    if not out["count"]:
        data["next_hint"] = "若图片较复杂或需要理解画面语义，可改用视觉模型（附图片对话会自动描述）或让用户提供更清晰的人脸照片。"
    return ok(summary, data)


register(
    ToolSpec(
        name="vision_emotion",
        display_name="表情识别（本地）",
        description=(
            "用本地小模型识别人脸表情（7 类：愤怒/厌恶/恐惧/开心/悲伤/惊讶/中性），返回每张人脸的框、类别、置信度与摘要。"
            "离线、快、不耗大模型 token；只要图片路径即可（用户上传的图片或工作区里的照片）。"
            "适合「这张照片什么表情 / 图里的人什么情绪」这类问题；理解画面语义、界面内容请用视觉模型（附图片对话）。"
        ),
        category="vision",
        args_model=VisionEmotionArgs,
        handler=_tool_vision_emotion,
        default_enabled=True,
        danger=False,
    )
)
