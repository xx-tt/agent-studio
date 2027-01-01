# -*- coding: utf-8 -*-
"""把表情识别权重 best.pt 导出为 ONNX（运行时只需 onnxruntime，不再依赖 PyTorch）。

用法（需在装有 torch + torchvision 的 Python 里运行）：
    python scripts/export_vision_emotion.py --ckpt D:/Doubao/毕业设计选题/vision/outputs/best.pt \
        --out backend/assets/vision/emotion_mobilenetv3.onnx

模型结构：torchvision.mobilenet_v3_small，分类头换成 7 类（FER2013 顺序）。
输入：1x3x224x224 float32（RGB，像素归一化到 [-1, 1]）；输出：1x7 logits。
"""
from __future__ import annotations

import argparse
from pathlib import Path


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ckpt", required=True, help="best.pt 路径")
    ap.add_argument("--out", required=True, help="输出 onnx 路径")
    args = ap.parse_args()

    import torch
    from torchvision.models import mobilenet_v3_small

    model = mobilenet_v3_small(weights=None)
    model.classifier[-1] = torch.nn.Linear(model.classifier[-1].in_features, 7)
    state = torch.load(args.ckpt, map_location="cpu")
    if isinstance(state, dict) and "state_dict" in state:
        state = state["state_dict"]
    model.load_state_dict(state, strict=True)
    model.eval()

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    dummy = torch.randn(1, 3, 224, 224)
    try:
        torch.onnx.export(
            model, dummy, str(out),
            input_names=["input"], output_names=["logits"],
            dynamic_axes={"input": {0: "batch"}, "logits": {0: "batch"}},
            opset_version=17,
            dynamo=False,
        )
    except TypeError:
        torch.onnx.export(
            model, dummy, str(out),
            input_names=["input"], output_names=["logits"],
            dynamic_axes={"input": {0: "batch"}, "logits": {0: "batch"}},
            opset_version=17,
        )
    print("exported:", out, out.stat().st_size, "bytes")

    # 自检：当前环境有 onnxruntime 时，校验 ONNX 与 torch 输出一致（不落地临时文件）
    import numpy as np

    try:
        import onnxruntime as ort

        x = np.random.randn(2, 3, 224, 224).astype(np.float32)
        with torch.no_grad():
            ref = model(torch.from_numpy(x)).numpy()
        sess = ort.InferenceSession(str(out), providers=["CPUExecutionProvider"])
        got = sess.run(None, {"input": x})[0]
        diff = float(np.max(np.abs(ref - got)))
        print("max_abs_diff:", diff)
        return 0 if diff < 1e-3 else 1
    except ImportError:
        print("onnxruntime 未安装，已跳过数值对齐自检（可在 backend 虚拟环境复测）")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
