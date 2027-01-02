"""执行验证器单测（独立脚本，不联网、不依赖 pytest，全部用 sources 注入假数据）。

运行：backend\\.venv\\Scripts\\python.exe backend\\tests\\test_verifier.py
退出码：0 全部通过 / 1 有失败项。
"""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import time
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

# 隔离数据目录，避免触碰真实 data/
_TMP = tempfile.mkdtemp(prefix="agent_verifier_test_")
os.environ["AGENT_DATA_DIR"] = _TMP

from PIL import Image, ImageDraw  # noqa: E402

from app.core.config import settings  # noqa: E402
from app.core.verifier import verify_condition  # noqa: E402

PASSED = 0
FAILED = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASSED, FAILED
    if cond:
        PASSED += 1
        print(f"PASS {name}")
    else:
        FAILED += 1
        print(f"FAIL {name} :: {detail[:400]}")


def white_image(w: int = 640, h: int = 360) -> Image.Image:
    return Image.new("RGB", (w, h), (255, 255, 255))


def black_box_image(w: int = 640, h: int = 360, box: tuple[int, int, int, int] = (40, 40, 240, 140)) -> Image.Image:
    """白底 + 一块黑色矩形（覆盖约 8.7% 屏幕，远大于 1% 阈值）。"""
    img = white_image(w, h)
    ImageDraw.Draw(img).rectangle(box, fill=(0, 0, 0))
    return img


def _dumps(r) -> str:
    try:
        return r.model_dump_json()[:420]
    except Exception:  # noqa: BLE001
        return str(r)[:420]


async def main() -> int:
    # ---------------- 1/2 window_title_contains ----------------
    titles_all = lambda: ["无标题 - Notepad", "计算器", {"title": "Chrome 首页", "process": "chrome.exe"}]  # noqa: E731
    r = await verify_condition("window_title_contains", "notepad", timeout=0, sources={"titles": titles_all})
    check(
        "1 window_title_contains 命中（忽略大小写）",
        r.verified is True
        and r.kind == "window_title_contains"
        and r.channel == "os"
        and r.observed.get("matched_title") == "无标题 - Notepad"
        and isinstance(r.observed.get("titles"), list)
        and len(r.observed["titles"]) == 3,
        _dumps(r),
    )

    r = await verify_condition(
        "window_title_contains", "绝不存在的窗口XYZ", timeout=0, sources={"titles": lambda: ["记事本", "计算器"]}
    )
    check(
        "2 window_title_contains 不命中，reason 含搜索词与候选",
        r.verified is False and "绝不存在的窗口XYZ" in r.reason and "记事本" in r.reason,
        _dumps(r),
    )

    # ---------------- 3 timeout>0 轮询生效 ----------------
    calls = {"n": 0}

    def titles_poll():
        calls["n"] += 1
        return ["计算器"] if calls["n"] == 1 else ["计算器", "目标窗口 - 记事本"]

    t0 = time.monotonic()
    r = await verify_condition("window_title_contains", "目标窗口", timeout=1.0, sources={"titles": titles_poll})
    dt = time.monotonic() - t0
    check(
        "3 timeout>0 第 1 次未命中、第 2 次命中 → 轮询通过",
        r.verified is True and calls["n"] == 2 and 0.3 <= dt <= 1.6,
        f"calls={calls['n']} dt={dt:.2f}s {_dumps(r)}",
    )

    # ---------------- 4 window 限定 ----------------
    windows = [
        {"title": "Alpha 记事本 - 草稿", "process": "alpha.exe"},
        {"title": "Beta 浏览器 - 首页", "process": "beta.exe"},
        {"title": "记事本 - 另一个窗口", "process": "notepad.exe"},
    ]
    r_hit = await verify_condition(
        "window_title_contains", "记事本", window="alpha", timeout=0, sources={"titles": lambda: windows}
    )
    r_miss = await verify_condition(
        "window_title_contains", "记事本", window="beta", timeout=0, sources={"titles": lambda: windows}
    )
    r_proc = await verify_condition(
        "window_title_contains", "记事本", window="beta.exe", timeout=0, sources={"titles": lambda: windows}
    )
    r_proc_hit = await verify_condition(
        "window_title_contains", "Beta", window="beta.exe", timeout=0, sources={"titles": lambda: windows}
    )
    check(
        "4 window 限定只看标题/进程名命中 window 的窗口",
        r_hit.verified is True
        and r_miss.verified is False
        and r_proc.verified is False
        and r_proc_hit.verified is True
        and r_hit.observed.get("matched_title") == "Alpha 记事本 - 草稿"
        and len(r_hit.observed.get("titles", [])) == 1,
        f"hit={_dumps(r_hit)} miss={_dumps(r_miss)} proc={_dumps(r_proc)}",
    )

    # ---------------- 5 ui_contains ----------------
    nodes = {
        "window": "无标题 - Notepad",
        "nodes": [{"name": "  Save  ", "type": "Button"}, {"name": "文本编辑器", "type": "Document"}],
    }
    r_ui = await verify_condition(
        "ui_contains", " save ", window="Notepad", timeout=0, sources={"ui_nodes": lambda w: nodes}
    )
    check(
        "5a ui_contains 大小写/空白容错并带 observed",
        r_ui.verified is True
        and r_ui.channel == "uia"
        and r_ui.observed.get("window") == "无标题 - Notepad"
        and r_ui.observed.get("node_count") == 2
        and r_ui.observed.get("matched") == "  Save  ",
        _dumps(r_ui),
    )
    r_ui2 = await verify_condition("ui_contains", "不存在的元素ZZZ", timeout=0, sources={"ui_nodes": lambda w: nodes})
    check("5b ui_contains 未命中", r_ui2.verified is False and "不存在的元素ZZZ" in r_ui2.reason, _dumps(r_ui2))
    r_ui3 = await verify_condition(
        "ui_contains",
        "Save",
        window="Nope",
        timeout=0,
        sources={"ui_nodes": lambda w: {"error": "没找到标题或进程包含「Nope」的窗口；当前可见窗口：记事本"}},
    )
    check(
        "5c ui_contains 窗口找不到 → false 且 reason 含「窗口未找到」",
        r_ui3.verified is False and "窗口未找到" in r_ui3.reason,
        _dumps(r_ui3),
    )
    # 注入 nodes 为纯列表的写法也支持
    r_ui4 = await verify_condition(
        "ui_contains", "文本编辑器", timeout=0, sources={"ui_nodes": lambda w: [{"name": "文本编辑器"}]}
    )
    check("5d ui_contains 注入纯列表也支持", r_ui4.verified is True and r_ui4.observed.get("matched") == "文本编辑器", _dumps(r_ui4))

    # ---------------- 5e/5f ui_contains 同时匹配元素 Value（M3.1） ----------------
    vnodes = {
        "window": "无标题 - Notepad",
        "nodes": [
            {"name": "文本编辑器", "value": "你好，世界"},
            {"name": "保存按钮", "value": "保存草稿"},
        ],
    }
    r_val = await verify_condition(
        "ui_contains", "你好", window="Notepad", timeout=0, sources={"ui_nodes": lambda w: vnodes}
    )
    check(
        "5e ui_contains 名称都不含、仅 Value 含 → verified=true 且 matched_field=value",
        r_val.verified is True
        and r_val.channel == "uia"
        and r_val.observed.get("matched_field") == "value"
        and r_val.observed.get("matched") == "你好，世界"
        and "（value）" in r_val.reason,
        _dumps(r_val),
    )
    r_pri = await verify_condition(
        "ui_contains", "保存", window="Notepad", timeout=0, sources={"ui_nodes": lambda w: vnodes}
    )
    check(
        "5f ui_contains 名称与 Value 同时含 → 优先命中名称（matched_field=name）",
        r_pri.verified is True
        and r_pri.observed.get("matched_field") == "name"
        and r_pri.observed.get("matched") == "保存按钮"
        and "（name）" in r_pri.reason,
        _dumps(r_pri),
    )

    # ---------------- 6 url_contains ----------------
    from app.tools import browser_tool  # noqa: E402

    class _FakePage:
        url = "https://github.com/xx-tt/agent-studio"

    old_page = browser_tool.manager._page
    try:
        browser_tool.manager._page = _FakePage()

        def _boom_url(w):
            raise AssertionError("无头 page 可用时不应走地址栏")

        r_head = await verify_condition(
            "url_contains", "GitHub.com", timeout=0, sources={"current_url": _boom_url}
        )
        check(
            "6a url_contains 无头 page 可用时优先 page.url",
            r_head.verified is True
            and r_head.channel == "browser"
            and r_head.observed.get("source") == "headless"
            and "github.com" in str(r_head.observed.get("url", "")),
            _dumps(r_head),
        )
        browser_tool.manager._page = None
        r_bar = await verify_condition(
            "url_contains", "GITHUB.COM", timeout=0, sources={"current_url": lambda w: "https://github.com/xx-tt"}
        )
        check(
            "6b url_contains page 为 None 时走地址栏来源",
            r_bar.verified is True and r_bar.observed.get("source") == "address_bar",
            _dumps(r_bar),
        )
        r_none = await verify_condition(
            "url_contains", "github.com", timeout=0, sources={"current_url": lambda w: ""}
        )
        check(
            "6c url_contains 两条来源都拿不到 → false 且 reason 写清来源",
            r_none.verified is False
            and "无头浏览器" in r_none.reason
            and "地址栏" in r_none.reason
            and r_none.observed.get("source") == "",
            _dumps(r_none),
        )
    finally:
        browser_tool.manager._page = old_page

    # ---------------- 7 screenshot_changed 带 baseline ----------------
    base_path = Path(_TMP) / "baseline.png"
    white_image().save(base_path)
    r_same = await verify_condition(
        "screenshot_changed", baseline=str(base_path), timeout=0, sources={"grab_screen": white_image}
    )
    check(
        "7a screenshot_changed 同图 → false",
        r_same.verified is False
        and r_same.channel == "screenshot"
        and r_same.observed.get("baseline_used") is True
        and r_same.observed.get("changed_ratio") == 0.0,
        _dumps(r_same),
    )
    r_diff = await verify_condition(
        "screenshot_changed", baseline=str(base_path), timeout=0, sources={"grab_screen": black_box_image}
    )
    check(
        "7b screenshot_changed 改动 >1% 像素 → true",
        r_diff.verified is True
        and float(r_diff.observed.get("changed_ratio", 0)) >= 0.01
        and r_diff.observed.get("baseline_used") is True,
        _dumps(r_diff),
    )

    # 工作区相对路径作为 baseline
    ws_shot = settings.workspace_dir / ".agent" / "screenshots"
    ws_shot.mkdir(parents=True, exist_ok=True)
    white_image().save(ws_shot / "base.png")
    r_rel = await verify_condition(
        "screenshot_changed", baseline=".agent/screenshots/base.png", timeout=0, sources={"grab_screen": black_box_image}
    )
    check(
        "7c baseline 支持工作区相对路径",
        r_rel.verified is True and r_rel.observed.get("baseline_used") is True,
        _dumps(r_rel),
    )
    r_nb = await verify_condition(
        "screenshot_changed", baseline="no/such/base.png", timeout=0, sources={"grab_screen": white_image}
    )
    check(
        "7d baseline 不存在 → false 且说明基线不可用",
        r_nb.verified is False and "基线截图不可用" in r_nb.reason and r_nb.observed.get("baseline_used") is False,
        _dumps(r_nb),
    )

    # ---------------- 8 screenshot_changed 无 baseline ----------------
    seq = [white_image(), black_box_image()]
    idx = {"n": 0}

    def grab_seq():
        img = seq[min(idx["n"], len(seq) - 1)]
        idx["n"] += 1
        return img

    r_chg = await verify_condition("screenshot_changed", timeout=0, sources={"grab_screen": grab_seq})
    check(
        "8a screenshot_changed 无 baseline 连续两次不同 → true",
        r_chg.verified is True
        and r_chg.observed.get("baseline_used") is False
        and r_chg.observed.get("samples") == 2
        and float(r_chg.observed.get("changed_ratio", 0)) >= 0.01,
        _dumps(r_chg),
    )
    r_same2 = await verify_condition("screenshot_changed", timeout=0, sources={"grab_screen": white_image})
    check(
        "8b screenshot_changed 无 baseline 两次相同 → false（reason 含「未给基线」）",
        r_same2.verified is False
        and "未给基线" in r_same2.reason
        and r_same2.observed.get("samples") == 2
        and r_same2.observed.get("baseline_used") is False,
        _dumps(r_same2),
    )

    # ---------------- 9 none / 未知 kind ----------------
    r_none_k = await verify_condition("none", timeout=0)
    check(
        "9a none → true 且 observed.no_criterion=true",
        r_none_k.verified is True and r_none_k.observed.get("no_criterion") is True and r_none_k.channel == "",
        _dumps(r_none_k),
    )
    r_unk = await verify_condition("whatever_kind", "x", timeout=0)
    check(
        "9b 未知 kind → false 且 reason 含「不支持的判据」",
        r_unk.verified is False and "不支持的判据" in r_unk.reason and r_unk.channel == "",
        _dumps(r_unk),
    )

    # ---------------- 10 注入采集函数抛异常 → false 且不外抛 ----------------
    def _throw_title():
        raise ValueError("boom-title")

    r_exc = await verify_condition("window_title_contains", "x", timeout=0, sources={"titles": _throw_title})
    check(
        "10a 标题采集异常 → false 且 reason 带异常类型与摘要",
        r_exc.verified is False and "ValueError" in r_exc.reason and "boom-title" in r_exc.reason,
        _dumps(r_exc),
    )

    def _throw_grab():
        raise RuntimeError("screen-broken")

    r_exc2 = await verify_condition("screenshot_changed", timeout=0, sources={"grab_screen": _throw_grab})
    check(
        "10b 截屏采集异常 → false 且 reason 带异常类型与摘要",
        r_exc2.verified is False and "RuntimeError" in r_exc2.reason and "screen-broken" in r_exc2.reason,
        _dumps(r_exc2),
    )

    def _throw_url(w):
        raise KeyError("url-broken")

    r_exc3 = await verify_condition(
        "url_contains", "x", timeout=0, sources={"current_url": _throw_url}
    )
    check(
        "10c 地址栏采集异常 → false 且 reason 带异常类型与摘要",
        r_exc3.verified is False and "KeyError" in r_exc3.reason and "url-broken" in r_exc3.reason,
        _dumps(r_exc3),
    )

    # ---------------- 11 依赖不可用 → deps_missing（不抛） ----------------
    from app.tools import desktop_tool  # noqa: E402

    old_req = desktop_tool._require_deps
    try:
        desktop_tool._require_deps = lambda: None
        r_dep = await verify_condition("window_title_contains", "记事本", timeout=0)
        check(
            "11 依赖不可用 → false、observed.deps_missing=true、reason 说明依赖",
            r_dep.verified is False and r_dep.observed.get("deps_missing") is True and "依赖" in r_dep.reason,
            _dumps(r_dep),
        )
    finally:
        desktop_tool._require_deps = old_req

    # ---------------- 12 空 value 判据不通过（避免恒命中） ----------------
    r_empty = await verify_condition(
        "window_title_contains", "   ", timeout=0, sources={"titles": lambda: ["记事本"]}
    )
    check(
        "12 空 value 判据不通过",
        r_empty.verified is False and r_empty.observed.get("value_empty") is True,
        _dumps(r_empty),
    )

    print(f"\n{PASSED}/{PASSED + FAILED} 项通过")
    return 0 if FAILED == 0 else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
