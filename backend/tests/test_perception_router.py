"""分层感知路由离线单测（独立脚本、不联网、不碰真实桌面、全部 sources 注入）。

运行：backend\\.venv\\Scripts\\python.exe backend\\tests\\test_perception_router.py
退出码：0 全部通过 / 1 有失败项。
"""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

# 隔离数据目录，避免触碰真实 data/
_TMP = tempfile.mkdtemp(prefix="agent_perception_test_")
os.environ["AGENT_DATA_DIR"] = _TMP

from PIL import Image  # noqa: E402

from app.core.perception_router import (  # noqa: E402
    RouteDecision,
    RouteStep,
    clear_log,
    extract_keywords,
    get_log,
    perceive,
    plan_channels,
)

PASSED = 0
FAILED = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASSED, FAILED
    if cond:
        PASSED += 1
        print(f"PASS {name}")
    else:
        FAILED += 1
        print(f"FAIL {name} :: {detail[:500]}")


def _dumps(d: RouteDecision) -> str:
    try:
        return d.model_dump_json()[:600]
    except Exception:  # noqa: BLE001
        return str(d)[:600]


def fake_img():
    return Image.new("RGB", (64, 36), (240, 240, 240))


class FakeVLM:
    """假 VLM：记录调用次数与参数。"""

    def __init__(self, result=(True, "假 VLM 描述：画面是记事本窗口", {"description": "假 VLM 描述：画面是记事本窗口"})):
        self.calls: list[tuple[str, str]] = []
        self.result = result

    def __call__(self, question: str, path: str):
        self.calls.append((question, path))
        return self.result


async def main() -> int:
    # ---------------- 1 extract_keywords ----------------
    kws = extract_keywords("确认记事本是否打开，Notepad2 和 GitHub github")
    check(
        "1 extract_keywords：中英混合、中文 2-gram、停用词被丢、去重",
        "记事" in kws
        and "打开" in kws
        and "notepad2" in kws
        and kws.count("github") == 1
        and "确认" not in kws
        and "是否" not in kws
        and all(k == k.lower() for k in kws)
        and all(len(k) >= 2 for k in kws),
        str(kws),
    )
    check(
        "1b extract_keywords：英文/数字词 ≥2 字符才保留（单字符丢弃）",
        extract_keywords("a b1 CD12") == ["b1", "cd12"],
        str(extract_keywords("a b1 CD12")),
    )

    # ---------------- 2 plan_channels ----------------
    c_def, r_def = plan_channels("记事本里有什么内容")
    c_br, r_br = plan_channels("看看浏览器页面有没有进 GitHub")
    c_ui, r_ui = plan_channels("画面上写了什么字")
    c_em, r_em = plan_channels("照片里这个人的表情是什么")
    check(
        "2 plan_channels：四类问题首通道分别 os / browser / uia / local_model",
        c_def[0] == "os"
        and c_br[0] == "browser"
        and c_ui[0] == "uia"
        and c_em[0] == "local_model"
        and c_def == ["os", "uia", "vlm"]
        and c_br == ["browser", "uia", "vlm"]
        and c_ui == ["uia", "vlm"]
        and c_em == ["local_model", "vlm"],
        f"def={c_def} br={c_br} ui={c_ui} em={c_em}",
    )
    c_novlm = [plan_channels(q, allow_vlm=False)[0] for q in ("记事本里有什么", "看看浏览器页面有没有进 GitHub", "画面上写了什么字", "照片里的表情")]
    check(
        "2b plan_channels：allow_vlm=False 后链里没有 vlm",
        all("vlm" not in c for c in c_novlm)
        and c_novlm[0] == ["os", "uia"]
        and c_novlm[1] == ["browser", "uia"]
        and c_novlm[2] == ["uia"]
        and c_novlm[3] == ["local_model"]
        and "未允许 VLM" in plan_channels("画面上写了什么字", allow_vlm=False)[1],
        str(c_novlm),
    )
    c_step, _ = plan_channels("确认一下", step_text="打开浏览器看看网页")
    check(
        "2c plan_channels：step_text 参与匹配；理由写明命中关键词",
        c_step[0] == "browser" and "命中浏览器类关键词" in r_br and "（浏览器）" in r_br and "默认" in r_def,
        f"step={c_step} r_br={r_br} r_def={r_def}",
    )

    # ---------------- 3 os 命中 ----------------
    vlm3 = FakeVLM()
    d3 = await perceive(
        "确认记事本是否打开",
        window="记事本",
        sources={
            "titles": lambda: [{"title": "无标题 - 记事本", "process": "notepad.exe", "visible": True}],
            "ui_nodes": lambda w: {"window": "无标题 - 记事本", "nodes": [{"name": "记事本", "value": ""}]},
            "vlm": vlm3,
        },
    )
    check(
        "3 os 命中 → channel=os、degraded=False、vlm_called=False、len(tried)==1",
        d3.channel == "os"
        and d3.degraded is False
        and d3.vlm_called is False
        and len(d3.tried) == 1
        and d3.tried[0].ok is True
        and d3.candidates == ["os", "uia", "vlm"]
        and d3.evidence.get("kind") == "windows"
        and d3.evidence.get("data", {}).get("matched") == "无标题 - 记事本"
        and "无标题 - 记事本" in d3.evidence.get("summary", "")
        and len(d3.evidence.get("summary", "")) <= 400
        and vlm3.calls == [],
        _dumps(d3),
    )

    # ---------------- 4 os 未命中、uia 命中 ----------------
    vlm4 = FakeVLM()
    d4 = await perceive(
        "确认记事本是否打开",
        window="记事本",
        sources={
            "titles": lambda: [{"title": "计算器", "process": "calc.exe", "visible": True}],
            "ui_nodes": lambda w: {"window": "无标题 - 记事本", "nodes": [{"name": "记事本 文本编辑器", "value": "你好"}]},
            "vlm": vlm4,
        },
    )
    check(
        "4 os 未命中、uia 命中 → channel=uia、degraded=True、len(tried)==2",
        d4.channel == "uia"
        and d4.degraded is True
        and d4.vlm_called is False
        and len(d4.tried) == 2
        and d4.tried[0].channel == "os"
        and d4.tried[0].ok is False
        and bool(d4.tried[0].note)
        and d4.tried[1].channel == "uia"
        and d4.tried[1].ok is True
        and d4.evidence.get("kind") == "ui_nodes"
        and d4.evidence.get("data", {}).get("window") == "无标题 - 记事本"
        and d4.evidence.get("data", {}).get("node_count") == 1
        and "命中" in d4.evidence.get("summary", "")
        and vlm4.calls == [],
        _dumps(d4),
    )

    # ---------------- 5 uia 空树、注入假 vlm 命中 ----------------
    vlm5 = FakeVLM()
    d5 = await perceive(
        "记事本窗口里写了什么字",
        sources={
            "titles": lambda: [],
            "ui_nodes": lambda w: {"window": "记事本", "nodes": []},
            "vlm": vlm5,
        },
    )
    ev5 = d5.evidence
    path5 = str(ev5.get("data", {}).get("path", ""))
    check(
        "5 uia 空树、注入假 vlm 命中 → channel=vlm、vlm_called=True、degraded=True",
        d5.channel == "vlm"
        and d5.vlm_called is True
        and d5.degraded is True
        and d5.candidates == ["uia", "vlm"]
        and len(d5.tried) == 2
        and d5.tried[0].channel == "uia"
        and d5.tried[0].ok is False
        and "元素树为空" in d5.tried[0].note
        and d5.tried[1].ok is True
        and ev5.get("kind") == "vlm_text"
        and ev5.get("summary") == "假 VLM 描述：画面是记事本窗口"
        and ev5.get("data", {}).get("description") == "假 VLM 描述：画面是记事本窗口"
        and len(vlm5.calls) == 1
        and "perception" in path5
        and Path(path5).is_file(),
        _dumps(d5),
    )

    # ---------------- 6 全失败 ----------------
    vlm6 = FakeVLM(result=(False, "尚未配置视觉模型", {}))
    d6 = await perceive(
        "记事本打开了吗",
        sources={
            "titles": lambda: [],
            "ui_nodes": lambda w: {"window": "", "nodes": []},
            "vlm": vlm6,
        },
    )
    check(
        "6 全失败 → channel=none、degraded=True、evidence 写「所有候选通道都未拿到证据」",
        d6.channel == "none"
        and d6.degraded is True
        and d6.vlm_called is True
        and len(d6.tried) == 3
        and all(s.ok is False for s in d6.tried)
        and d6.evidence.get("kind") == ""
        and d6.evidence.get("summary") == "所有候选通道都未拿到证据"
        and "未配置视觉模型" in d6.tried[2].note,
        _dumps(d6),
    )

    # ---------------- 7 关键断言：接口通道命中时假 vlm 调用次数 == 0 ----------------
    vlm7 = FakeVLM()
    url7 = "https://github.com/xx-tt/agent-studio"
    d7 = await perceive(
        "看看浏览器页面有没有进 GitHub",
        sources={"current_url": lambda w: url7, "vlm": vlm7},
    )
    check(
        "7 关键断言：browser 接口命中时假 vlm 调用次数 == 0",
        d7.channel == "browser"
        and d7.degraded is False
        and d7.vlm_called is False
        and len(d7.tried) == 1
        and len(vlm7.calls) == 0
        and d7.evidence.get("kind") == "url"
        and d7.evidence.get("summary") == url7
        and d7.evidence.get("data", {}).get("url") == url7
        and d7.evidence.get("data", {}).get("source") == "address_bar",
        _dumps(d7),
    )
    # 无头浏览器 page.url 分支（source=headless，不调注入的 current_url）
    from app.tools import browser_tool  # noqa: E402

    class _FakePage:
        url = "https://github.com/xx-tt/agent-studio/issues"

    old_page = browser_tool.manager._page
    try:
        browser_tool.manager._page = _FakePage()

        def _boom_url(w):
            raise AssertionError("无头 page 可用时不应走地址栏")

        d7b = await perceive(
            "网页是否到了 GitHub",
            sources={"current_url": _boom_url, "vlm": FakeVLM()},
        )
    finally:
        browser_tool.manager._page = old_page
    check(
        "7b browser 无头 page.url 分支 → data.source=headless",
        d7b.channel == "browser"
        and d7b.evidence.get("data", {}).get("source") == "headless"
        and "github.com" in d7b.evidence.get("data", {}).get("url", ""),
        _dumps(d7b),
    )

    # ---------------- 8 表情问题 → local_model 命中 ----------------
    vlm8 = FakeVLM()
    seen_path = {"p": ""}

    def emotion_hit(png_path: str):
        seen_path["p"] = png_path
        return {
            "count": 2,
            "faces": [
                {"index": 1, "emotion": "Happy", "emotion_cn": "开心", "confidence": 0.91},
                {"index": 2, "emotion": "Sad", "emotion_cn": "悲伤", "confidence": 0.62},
            ],
            "summary": "检测到 2 张人脸：1号 开心（0.91）、2号 悲伤（0.62）",
        }

    d8 = await perceive(
        "照片里这个人的表情是什么",
        sources={"grab_screen": fake_img, "emotion": emotion_hit, "vlm": vlm8},
    )
    check(
        "8 表情问题 local_model 命中（假 emotion count=2）→ vlm_called=False",
        d8.channel == "local_model"
        and d8.degraded is False
        and d8.vlm_called is False
        and len(d8.tried) == 1
        and d8.evidence.get("kind") == "emotion"
        and d8.evidence.get("data", {}).get("count") == 2
        and len(d8.evidence.get("data", {}).get("faces", [])) == 2
        and "2 张人脸" in d8.evidence.get("summary", "")
        and vlm8.calls == [],
        _dumps(d8),
    )
    check(
        "8b local_model 临时 png 不落工作区且用后即删",
        bool(seen_path["p"])
        and not Path(seen_path["p"]).exists()
        and "perception" not in seen_path["p"].replace("\\", "/"),
        str(seen_path["p"]),
    )

    # ---------------- 9 表情问题 local_model 无人脸 → 降级 vlm ----------------
    vlm9 = FakeVLM()
    d9 = await perceive(
        "照片里这个人的表情是什么",
        sources={
            "grab_screen": fake_img,
            "emotion": lambda p: {"count": 0, "faces": [], "summary": "未检测到人脸"},
            "vlm": vlm9,
        },
    )
    check(
        "9 local_model 无人脸（count=0）→ 降级 vlm，vlm_called=True",
        d9.channel == "vlm"
        and d9.vlm_called is True
        and d9.degraded is True
        and len(d9.tried) == 2
        and d9.tried[0].channel == "local_model"
        and d9.tried[0].ok is False
        and "未检测到人脸" in d9.tried[0].note
        and d9.tried[1].ok is True
        and len(vlm9.calls) == 1,
        _dumps(d9),
    )
    # 假 emotion 判定 count>0 但只给 faces 不给 summary 时也能拼出摘要
    d9b = await perceive(
        "表情",
        sources={
            "grab_screen": fake_img,
            "emotion": lambda p: {"count": 1, "faces": [{"emotion_cn": "开心", "confidence": 0.8}]},
            "vlm": FakeVLM(),
        },
    )
    check(
        "9b local_model 注入缺 summary 时按 faces 拼摘要",
        d9b.channel == "local_model" and "1 张人脸" in d9b.evidence.get("summary", ""),
        _dumps(d9b),
    )

    # ---------------- 10 allow_vlm=False 且前序全失败 ----------------
    d10_novlm = await perceive(
        "记事本打开了吗",
        allow_vlm=False,
        sources={"titles": lambda: [], "ui_nodes": lambda w: {"window": "", "nodes": []}},
    )
    # 注入了 vlm 的场景：按契约 allow_vlm 被放宽（链保留 vlm），用表情链验证
    vlm10 = FakeVLM(result=(False, "未配置视觉模型", {}))
    d10_inj = await perceive(
        "照片里这个人的表情是什么",
        allow_vlm=False,
        sources={"grab_screen": fake_img, "emotion": lambda p: {"count": 0, "faces": []}, "vlm": vlm10},
    )
    d10_plain_chain, _ = plan_channels("记事本打开了吗", allow_vlm=False)
    check(
        "10 allow_vlm=False 且前序全失败 → channel=none、vlm_called=False（不注入 vlm）",
        d10_novlm.channel == "none"
        and d10_novlm.vlm_called is False
        and d10_novlm.candidates == ["os", "uia"]
        and len(d10_novlm.tried) == 2
        and d10_plain_chain == ["os", "uia"],
        _dumps(d10_novlm),
    )
    check(
        "10b allow_vlm=False 但 sources 注入了 vlm → 视为可用（链保留 vlm 并真的调用）",
        d10_inj.channel == "none"
        and d10_inj.vlm_called is True
        and d10_inj.candidates == ["local_model", "vlm"]
        and len(vlm10.calls) == 1,
        _dumps(d10_inj),
    )

    # ---------------- 11 某通道注入抛异常 → 该步 ok=False、继续下一通道、不外抛 ----------------
    def _throw_titles():
        raise RuntimeError("boom-screen")

    d11 = await perceive(
        "记事本打开了吗",
        sources={
            "titles": _throw_titles,
            "ui_nodes": lambda w: {"window": "记事本", "nodes": [{"name": "记事本 文本编辑器", "value": "x"}]},
            "vlm": FakeVLM(),
        },
    )
    check(
        "11 通道注入抛异常 → 该步 ok=False + note 含异常类型与摘要，继续下一通道、不外抛",
        d11.channel == "uia"
        and d11.degraded is True
        and len(d11.tried) == 2
        and d11.tried[0].channel == "os"
        and d11.tried[0].ok is False
        and "RuntimeError" in d11.tried[0].note
        and "boom-screen" in d11.tried[0].note
        and len(d11.tried[0].note) <= 80
        and d11.tried[1].ok is True,
        _dumps(d11),
    )
    # vlm 注入抛异常 → 全失败也不外抛
    d11b = await perceive(
        "记事本窗口里写了什么字",
        sources={
            "ui_nodes": lambda w: {"window": "", "nodes": []},
            "vlm": lambda q, p: (_ for _ in ()).throw(ValueError("vlm-broken")),
        },
    )
    check(
        "11b vlm 注入抛异常 → 收成该步失败、channel=none、不外抛",
        d11b.channel == "none"
        and d11b.vlm_called is True
        and d11b.tried[-1].ok is False
        and "ValueError" in d11b.tried[-1].note
        and "vlm-broken" in d11b.tried[-1].note,
        _dumps(d11b),
    )

    # ---------------- 12 日志 ----------------
    clear_log()
    hit_sources = {"titles": lambda: [{"title": "无标题 - 记事本", "process": "notepad.exe", "visible": True}]}
    da = await perceive("记事本第一问", window="记事本", sources=hit_sources)
    db = await perceive("记事本第二问", window="记事本", sources=hit_sources)
    logs = get_log(5)
    keys_ok = all(
        {"ts", "question", "channel", "candidates", "degraded", "vlm_called", "elapsed_ms", "tried"} <= set(it.keys())
        and all({"channel", "ok", "elapsed_ms"} <= set(t.keys()) for t in it.get("tried", []))
        for it in logs
    )
    check(
        "12 日志：get_log 旧→新顺序、len 正确、字段齐全",
        len(logs) == 2
        and logs[0]["question"].startswith("记事本第一问")
        and logs[1]["question"].startswith("记事本第二问")
        and logs[0]["channel"] == "os"
        and keys_ok
        and (da.channel, db.channel) == ("os", "os"),
        str(logs)[:400],
    )
    one = get_log(1)
    check(
        "12b get_log(limit) 只取最近 N 条；limit<=0 返回空",
        len(one) == 1
        and one[0]["question"].startswith("记事本第二问")
        and get_log(0) == []
        and get_log(-3) == [],
        str(one)[:200],
    )
    # maxlen=100：塞 105 条后只保留最近 100 条
    clear_log()
    for i in range(105):
        await perceive(f"记事本第{i}问", window="记事本", sources=hit_sources)
    all_logs = get_log(200)
    check(
        "12c 日志 deque maxlen=100：写 105 条只保留最近 100 条",
        len(all_logs) == 100
        and all_logs[0]["question"].startswith("记事本第5问")
        and all_logs[-1]["question"].startswith("记事本第104问"),
        f"len={len(all_logs)} first={all_logs[0]['question'] if all_logs else ''} last={all_logs[-1]['question'] if all_logs else ''}",
    )
    clear_log()
    check("12d clear_log 清空日志", get_log(20) == [], str(get_log(20))[:200])

    # ---------------- 13 RouteDecision / RouteStep 结构 ----------------
    fields = set(RouteDecision.model_fields.keys())
    step_fields = set(RouteStep.model_fields.keys())
    check(
        "13 RouteDecision / RouteStep 字段与契约一致",
        fields == {"question", "channel", "reason", "candidates", "tried", "degraded", "vlm_called", "evidence", "elapsed_ms"}
        and step_fields == {"channel", "ok", "elapsed_ms", "note"}
        and isinstance(d3.elapsed_ms, int)
        and d3.elapsed_ms >= 0
        and all(isinstance(s.elapsed_ms, int) and s.elapsed_ms >= 0 for s in d6.tried)
        and bool(d3.reason),
        f"fields={sorted(fields)} step={sorted(step_fields)}",
    )

    # ---------------- 14 默认链 + 空关键词/无窗口 分支 ----------------
    d14 = await perceive(
        "???",
        sources={"titles": lambda: [{"title": "Alpha", "visible": True}, {"title": "Beta", "visible": False}]},
    )
    check(
        "14 无关键词时 os 以「≥1 个可见窗口」为有效证据（不可见窗口不计）",
        d14.channel == "os"
        and d14.candidates[0] == "os"
        and d14.evidence.get("data", {}).get("titles") == ["Alpha"]
        and d14.evidence.get("data", {}).get("matched") == ""
        and "Alpha" in d14.evidence.get("summary", ""),
        _dumps(d14),
    )
    # os 命中但 keywords 匹配窗口进程名
    d14b = await perceive(
        "看看 calc 在不在",
        sources={"titles": lambda: [{"title": "无标题", "process": "calc.exe", "visible": True}], "vlm": FakeVLM()},
    )
    check(
        "14b os 关键词命中进程名也算命中",
        d14b.channel == "os" and d14b.evidence.get("data", {}).get("matched") == "无标题",
        _dumps(d14b),
    )

    print(f"\n{PASSED}/{PASSED + FAILED} 项通过")
    return 0 if FAILED == 0 else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
