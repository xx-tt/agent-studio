"""本地视觉模型：人脸表情识别（离线小模型）。

来源：毕业设计「面向大模型智能体的视觉感知工具接入」独立视觉模块
（MobileNetV3-Small 在 FER2013 上微调，测试集准确率 68.96%），已导出为 ONNX，
运行时只依赖 onnxruntime + opencv，不加载 PyTorch。

- 人脸检测：YuNet（yunet.onnx），letterbox 到 640x640；
- 表情分类：emotion_mobilenetv3.onnx，输入 224x224 RGB、归一化到 [-1,1]，输出 7 类 logits；
- 与视觉大模型（core/vision.py）分工：本模块只做「快、便宜、离线」的确定性本地识别；
  理解画面语义/界面交给已配置的 VLM（qwen4-max）。
- 模型文件随仓库放在 backend/assets/vision/（打包时随 backend 一起分发）；
  也可用环境变量 AGENT_VISION_MODEL_DIR 覆盖，或回退到 <data>/models/vision/。
  依赖或模型缺失时抛 EmotionUnavailable（带 code），由调用方转成可读失败信封。
"""

from __future__ import annotations

import os
import tempfile
import threading
from pathlib import Path
from typing import Any

from app.core.config import settings

# FER2013 的 emotion 编码顺序
EMOTIONS = ("Angry", "Disgust", "Fear", "Happy", "Sad", "Surprise", "Neutral")
EMOTION_CN = ("愤怒", "厌恶", "恐惧", "开心", "悲伤", "惊讶", "中性")

IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".bmp", ".webp")
MAX_IMAGE_BYTES = 20 * 1024 * 1024
INPUT_SIZE = 224
DET_SIZE = 640
DET_SCORE_THRESHOLD = 0.7
DET_NMS_THRESHOLD = 0.3
DET_TOP_K = 5000
MAX_FACES = 8

EMOTION_MODEL_NAME = "emotion_mobilenetv3.onnx"
YUNET_MODEL_NAME = "yunet.onnx"

_lock = threading.Lock()
_session_cache: dict[str, Any] = {}
_log_silenced = False


class EmotionUnavailable(RuntimeError):
    """本地表情识别不可用（缺依赖 / 缺模型 / 模型加载失败）。"""

    def __init__(self, message: str, code: str = "deps_missing") -> None:
        super().__init__(message)
        self.code = code


_ASSETS_DIR = Path(__file__).resolve().parents[2] / "assets" / "vision"


def model_dir() -> Path:
    """模型目录优先级：环境变量 > 仓库随附资源（backend/assets/vision）> 数据目录 models/vision。"""
    override = os.environ.get("AGENT_VISION_MODEL_DIR", "").strip()
    if override:
        return Path(override)
    if (_ASSETS_DIR / EMOTION_MODEL_NAME).is_file() and (_ASSETS_DIR / YUNET_MODEL_NAME).is_file():
        return _ASSETS_DIR
    return settings.models_dir / "vision"


def model_status() -> dict[str, Any]:
    """返回本地视觉模型可用性（只读，不加载模型）。"""
    base = model_dir()
    emo = base / EMOTION_MODEL_NAME
    yunet = base / YUNET_MODEL_NAME
    missing = [p.name for p in (emo, yunet) if not p.is_file()]
    deps_missing: list[str] = []
    try:
        import cv2  # noqa: F401
    except Exception:  # noqa: BLE001
        deps_missing.append("opencv-python-headless")
    try:
        import onnxruntime  # noqa: F401
    except Exception:  # noqa: BLE001
        deps_missing.append("onnxruntime")
    if deps_missing:
        return {
            "available": False,
            "code": "deps_missing",
            "reason": f"缺少本地视觉依赖：{', '.join(deps_missing)}（在 backend 虚拟环境执行 pip install {' '.join(deps_missing)}）",
            "model_dir": str(base),
            "missing": missing + deps_missing,
        }
    if missing:
        return {
            "available": False,
            "code": "no_model",
            "reason": f"缺少本地视觉模型文件：{', '.join(missing)}（应位于 {base}）",
            "model_dir": str(base),
            "missing": missing,
        }
    return {
        "available": True,
        "code": "",
        "reason": "",
        "model_dir": str(base),
        "emotion_model": EMOTION_MODEL_NAME,
        "face_detector": YUNET_MODEL_NAME,
    }


def _import_backend():
    try:
        import cv2
        import numpy as np
        import onnxruntime as ort
    except Exception as exc:  # noqa: BLE001
        raise EmotionUnavailable(
            f"本地视觉依赖不可用（{type(exc).__name__}）：请在 backend 虚拟环境安装 opencv-python-headless 与 onnxruntime",
            code="deps_missing",
        ) from exc
    global _log_silenced
    if not _log_silenced:
        try:  # 屏蔽 OpenCV DNN 每次推理的 WARN 噪声（不影响功能）
            cv2.utils.logging.setLogLevel(cv2.utils.logging.LOG_LEVEL_SILENT)
        except Exception:  # noqa: BLE001
            pass
        _log_silenced = True
    return cv2, np, ort


def _ascii_path(path: Path) -> Path:
    """OpenCV 的 C++ ONNX 读取器不支持中文路径：遇到非 ASCII 路径就复制到临时目录再用。"""
    if str(path).isascii():
        return path
    try:
        digest = abs(hash(str(path)))
        target = Path(tempfile.gettempdir()) / f"agent_vision_{digest}_{path.name}"
        if not target.is_file() or target.stat().st_size != path.stat().st_size:
            target.write_bytes(path.read_bytes())
        if str(target).isascii():
            return target
        return target
    except Exception:  # noqa: BLE001
        return path


def _imread_unicode(cv2, np, path: Path):
    """cv2.imread 不支持中文路径，改用字节读取 + imdecode。"""
    data = np.fromfile(str(path), dtype=np.uint8)
    if data.size == 0:
        raise ValueError(f"无法读取图片（空文件）：{path.name}")
    img = cv2.imdecode(data, cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError(f"无法解码图片（可能不是有效图片）：{path.name}")
    return img


def _imwrite_unicode(cv2, path: Path, img) -> None:
    ok_, buf = cv2.imencode(path.suffix or ".png", img)
    if not ok_:
        raise ValueError("标注图编码失败")
    path.parent.mkdir(parents=True, exist_ok=True)
    buf.tofile(str(path))


def _get_session(ort, model_path: Path):
    key = f"{model_path}|{model_path.stat().st_mtime_ns}"
    with _lock:
        sess = _session_cache.get("emotion")
        if sess is not None and _session_cache.get("key") == key:
            return sess
        try:
            sess = ort.InferenceSession(
                str(_ascii_path(model_path)), providers=["CPUExecutionProvider"]
            )
        except Exception as exc:  # noqa: BLE001
            raise EmotionUnavailable(f"表情模型加载失败：{type(exc).__name__}: {str(exc)[:120]}", code="model_error") from exc
        _session_cache["emotion"] = sess
        _session_cache["key"] = key
        return sess


def _detect_faces(cv2, np, image_bgr, yunet_path: Path) -> list[tuple[int, int, int, int]]:
    """YuNet 人脸检测：letterbox 到 640x640 再映射回原图，返回 [(x, y, w, h), ...]。"""
    h, w = image_bgr.shape[:2]
    scale = min(DET_SIZE / w, DET_SIZE / h)
    nw, nh = max(1, int(round(w * scale))), max(1, int(round(h * scale)))
    resized = cv2.resize(image_bgr, (nw, nh), interpolation=cv2.INTER_AREA)
    canvas = np.full((DET_SIZE, DET_SIZE, 3), 114, dtype=np.uint8)
    canvas[0:nh, 0:nw] = resized
    try:
        detector = cv2.FaceDetectorYN.create(
            str(_ascii_path(yunet_path)), "", (DET_SIZE, DET_SIZE),
            DET_SCORE_THRESHOLD, DET_NMS_THRESHOLD, DET_TOP_K,
        )
        _, faces = detector.detect(canvas)
    except Exception as exc:  # noqa: BLE001
        raise EmotionUnavailable(f"人脸检测失败：{type(exc).__name__}: {str(exc)[:120]}", code="model_error") from exc
    out: list[tuple[int, int, int, int]] = []
    if faces is None:
        return out
    for f in faces:
        x, y, fw, fh = f[0] / scale, f[1] / scale, f[2] / scale, f[3] / scale
        out.append((int(x), int(y), int(fw), int(fh)))
    return out


def _classify_face(cv2, np, ort, face_bgr, session) -> dict[str, Any]:
    """单张人脸 → 7 类表情概率与 Top 结果。预处理与训练时一致：Resize224 + RGB + Normalize(0.5,0.5)。"""
    rgb = cv2.cvtColor(face_bgr, cv2.COLOR_BGR2RGB)
    rgb = cv2.resize(rgb, (INPUT_SIZE, INPUT_SIZE), interpolation=cv2.INTER_LINEAR)
    x = rgb.astype(np.float32) / 255.0
    x = (x - 0.5) / 0.5
    x = np.transpose(x, (2, 0, 1))[None, ...]
    input_name = session.get_inputs()[0].name
    logits = session.run(None, {input_name: x})[0][0]
    logits = logits - float(np.max(logits))
    exp = np.exp(logits)
    probs = exp / float(exp.sum())
    order = np.argsort(-probs)
    ranking = [
        {"emotion": EMOTIONS[int(i)], "emotion_cn": EMOTION_CN[int(i)], "confidence": round(float(probs[int(i)]), 4)}
        for i in order
    ]
    top = ranking[0]
    return {
        "emotion": top["emotion"],
        "emotion_cn": top["emotion_cn"],
        "confidence": top["confidence"],
        "top3": ranking[:3],
    }


def analyze_array(image_bgr, *, annotated_path: str | Path | None = None) -> dict[str, Any]:
    """对 BGR 图像数组做表情识别；可选输出标注图（英文标签，避免 OpenCV 中文乱码）。"""
    cv2, np, ort = _import_backend()
    status = model_status()
    if not status["available"]:
        raise EmotionUnavailable(status["reason"], code=status["code"] or "unavailable")
    base = model_dir()
    session = _get_session(ort, base / EMOTION_MODEL_NAME)
    boxes = _detect_faces(cv2, np, image_bgr, base / YUNET_MODEL_NAME)

    img = image_bgr.copy() if annotated_path else image_bgr
    faces: list[dict[str, Any]] = []
    for i, (x, y, w, h) in enumerate(boxes[:MAX_FACES]):
        x0, y0 = max(0, x), max(0, y)
        x1, y1 = min(img.shape[1], x + w), min(img.shape[0], y + h)
        if x1 - x0 < 8 or y1 - y0 < 8:
            continue
        face = img[y0:y1, x0:x1]
        res = _classify_face(cv2, np, ort, face, session)
        res["index"] = i + 1
        res["box"] = [int(x), int(y), int(w), int(h)]
        faces.append(res)
        if annotated_path:
            cv2.rectangle(img, (x, y), (x + w, y + h), (0, 200, 0), 2)
            cv2.putText(
                img, f"{res['emotion']} {res['confidence']:.2f}",
                (x, max(12, y - 8)), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 200, 0), 2,
            )

    if annotated_path and faces:
        _imwrite_unicode(cv2, Path(annotated_path), img)

    if not faces:
        summary = "未检测到人脸（照片里需要清晰可见的人脸；太远、太小、遮挡或纯文字截图通常识别不到）"
    else:
        parts = [f"{f['index']}号 {f['emotion_cn']}（{f['confidence']:.2f}）" for f in faces]
        stage = max(faces, key=lambda f: f["confidence"])
        summary = f"检测到 {len(faces)} 张人脸：" + "、".join(parts) + f"；最显著的是 {stage['index']}号 {stage['emotion_cn']}"
    return {
        "faces": faces,
        "count": len(faces),
        "summary": summary,
        "annotated": bool(annotated_path and faces),
    }


def analyze_image(image_path: str | Path, *, annotated_path: str | Path | None = None) -> dict[str, Any]:
    """对图片文件做表情识别（支持中文路径）。"""
    cv2, np, _ort = _import_backend()
    p = Path(image_path)
    if not p.is_file():
        raise ValueError(f"图片不存在：{p.name}")
    if p.suffix.lower() not in IMAGE_EXTS:
        raise ValueError(f"不支持的图片格式：{p.suffix}（支持 {' / '.join(IMAGE_EXTS)}）")
    if p.stat().st_size > MAX_IMAGE_BYTES:
        raise ValueError("图片超过 20MB，本地表情识别无法处理")
    img = _imread_unicode(cv2, np, p)
    return analyze_array(img, annotated_path=annotated_path)


__all__ = [
    "EMOTIONS",
    "EMOTION_CN",
    "IMAGE_EXTS",
    "EmotionUnavailable",
    "analyze_array",
    "analyze_image",
    "model_dir",
    "model_status",
]
