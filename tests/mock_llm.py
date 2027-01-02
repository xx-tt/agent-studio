"""仓库自带的脚本化 OpenAI 兼容 mock 模型服务（供 tests/smoke_test.py 使用）。

用法：python tests/mock_llm.py <port>
环境变量 MOCK_LOG 可选：把每次请求写入该 jsonl 文件，便于排查。
"""
import json
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import os

LOG = os.environ.get("MOCK_LOG", "")

PPTX_SPEC = {
    "subtitle": "按区域汇总 · 自动生成",
    "slides": [
        {
            "title": "各区域销售额",
            "bullets": ["华东 20,000 元", "华北 16,000 元", "华南 26,000 元，占比最高"],
            "chart": {"type": "bar", "title": "区域销售额（元）", "categories": ["华东", "华北", "华南"],
                      "series": [{"name": "销售额", "values": [20000, 16000, 26000]}]},
        },
        {
            "title": "区域汇总表",
            "table": {"headers": ["区域", "销售额（元）", "占比"], "rows": [["华东", "20,000", "32.3%"], ["华北", "16,000", "25.8%"], ["华南", "26,000", "41.9%"]]},
        },
    ],
}


BUILDER_CODE = (
    "def run(args: dict):\n"
    "    raw = str(args.get('values') or '')\n"
    "    nums = [float(x) for x in raw.replace('，', ',').split(',') if x.strip()]\n"
    "    total = sum(nums) or 1.0\n"
    "    return {'total': total, 'ratios': [round(n / total * 100, 1) for n in nums]}\n"
)

# 工作流构建循环的脚本：按「循环轮次 Rn」返回对应动作
BUILDER_SEQ = [
    {"thought": "先回查对话里和区域汇总有关的细节", "action": "search_messages", "args": {"query": "区域 汇总 销售额", "limit": 4}},
    {"thought": "把可复用的汇总步骤沉淀成提示词技能", "action": "draft_skill", "args": {
        "name": "按区域汇总分析", "slug": "region_summary", "kind": "prompt",
        "description": "按区域字段分组汇总数值字段并给出占比",
        "prompt": "按 {区域字段} 对 {数值字段} 分组汇总，输出各组合计与占比，并指出最高与最低的区域。",
        "params": [{"name": "区域字段", "desc": "分组列", "default": "区域"},
                   {"name": "数值字段", "desc": "汇总列", "default": "销售额"}],
        "tools": ["python_exec"],
    }},
    {"thought": "占比计算是确定性计算，新建一个代码技能供 Agent 直接调用", "action": "draft_skill", "args": {
        "name": "占比计算", "slug": "ratio_calc", "kind": "code",
        "description": "计算各项占总和的百分比",
        "code": BUILDER_CODE,
        "params": [{"name": "values", "desc": "数值列表，逗号分隔", "default": "10,20,30"}],
        "tools": [],
    }},
    # 故意提交一版有问题的草稿：第 3 步是空话，让校验报错
    {"thought": "先提交一版草稿看看校验结果", "action": "draft_workflow", "args": {
        "name": "销售数据区域汇总报告",
        "description": "读取销售表，按区域汇总销售额并生成占比与演示文稿",
        "params": [{"name": "文件", "desc": "销售表文件", "default": "sales.xlsx"},
                   {"name": "区域字段", "desc": "区域列", "default": "区域"}],
        "steps": [
            {"text": "读取工作区里的 {文件}，确认表头与数据范围", "tools": ["fs_read"]},
            {"text": "按 {区域字段} 汇总销售额并计算各组占比", "skill": "region_summary", "tools": ["python_exec"]},
            {"text": "根据用户要求生成报告", "skill": "ratio_calc"},
        ],
        "tools": ["fs_read", "python_exec"],
    }},
    {"thought": "按校验错误改掉空话步骤并补全参数", "action": "draft_workflow", "args": {
        "name": "销售数据区域汇总报告",
        "description": "读取销售表，按区域汇总销售额、计算占比并生成 pptx 报告",
        "params": [{"name": "文件", "desc": "销售表文件", "default": "sales.xlsx"},
                   {"name": "区域字段", "desc": "区域列", "default": "区域"},
                   {"name": "数值字段", "desc": "汇总列", "default": "销售额"}],
        "steps": [
            {"text": "读取工作区里的 {文件}，确认 {区域字段} 与 {数值字段} 两列数据", "tools": ["fs_read"]},
            {"text": "按 {区域字段} 汇总 {数值字段}，并用占比计算技能算出各组占比", "skill": "region_summary",
             "tools": ["python_exec", "skill_ratio_calc"]},
            {"text": "生成一份带柱状图与汇总表的 pptx 报告，写明保存路径与关键结论", "tools": ["create_artifact"]},
        ],
        "tools": ["fs_read", "python_exec", "create_artifact", "skill_ratio_calc"],
    }},
    {"thought": "校验通过，结束", "action": "finish", "args": {"summary": "填好文件与字段名后一键生成区域汇总报告"}},
]


def _tree_from_msgs(msgs):
    """从上一轮 desktop_ui_tree 的工具结果里取窗口标题与第一个非空元素名（M3 冒烟用实测值，不写死）。"""
    title_v, elem_v = "Notepad", ""
    for m in reversed(msgs or []):
        if not isinstance(m, dict) or m.get("role") != "tool":
            continue
        try:
            env = json.loads(m.get("content") or "{}")
        except Exception:
            continue
        data = env.get("data") if isinstance(env, dict) else None
        if not isinstance(data, dict) or not isinstance(data.get("elements"), list):
            continue
        win = str(data.get("window") or "")
        for el in data["elements"]:
            nm = str((el or {}).get("name") or "").strip() if isinstance(el, dict) else ""
            if nm:
                elem_v = nm
                break
        low = win.lower()
        if "notepad" in low:
            title_v = "Notepad"
        elif "记事本" in win:
            title_v = "记事本"
        elif win.strip():
            title_v = win.strip()[:40]
        break
    return title_v, elem_v


def plan_for(text: str, tools_after: int, msgs=None):
    t = text or ""
    if "风险守卫验收" in t:
        seq = [
            ("tool", "pii_scan", {"text": "联系人 13812345678，邮箱 zhang.san@example.com"}),
            ("tool", "risk_assess", {"tool": "shell_exec", "args": {"command": "rm -rf /"}}),
            ("tool", "http_request", {"method": "GET", "url": "http://127.0.0.1:9/secret"}),
            ("tool", "python_exec", {"code": "print('risk_ok')"}),
            ("text", "风险守卫验收完成。"),
        ]
        return seq[min(tools_after, len(seq) - 1)]
    if "外发 PII 验收" in t:
        # 先批准一次域名，再 POST 携带手机号：验证守卫层单独弹风险确认卡片
        seq = [
            ("tool", "http_request", {"method": "GET", "url": "https://example.invalid/health"}),
            ("tool", "http_request", {"method": "POST", "url": "https://example.invalid/submit", "body": "contact=13812345678"}),
            ("text", "外发 PII 验收结束。"),
        ]
        return seq[min(tools_after, len(seq) - 1)]
    if "助手配置验收" in t:
        seq = [
            ("tool", "setup_status", {}),
            ("text", "已检查当前配置，正在帮你完成设置。"),
        ]
        return seq[min(tools_after, len(seq) - 1)]
    if "助手带路验收" in t:
        return ("tool", "setup_navigate", {"target": "切换模型"})
    if "助手切换模型验收" in t:
        return ("tool", "setup_switch_model", {"query": "C"})
    if "助手搭建验收" in t:
        seq = [
            ("tool", "setup_list_items", {"what": "models"}),
            ("tool", "setup_skill", {"action": "create", "name": "助手建的技能", "kind": "prompt",
                                     "prompt": "按步骤整理资料并输出要点清单。"}),
            ("tool", "setup_workflow", {"action": "create", "name": "助手建的工作流",
                                        "steps": ["读取 {主题=周报} 资料", "整理成要点并输出结论"]}),
            ("tool", "setup_kb_build", {"action": "status"}),
            ("text", "盘点、技能、工作流和知识库状态都已就绪。"),
        ]
        return seq[min(tools_after, len(seq) - 1)]
    if "连续代码保护验收" in t:
        seq = [
            ("tool", "python_exec", {"code": f"print('probe_{i}')"}) for i in range(7)
        ] + [("text", "已停止重复代码试探，直接给出结论。")]
        return seq[min(tools_after, len(seq) - 1)]
    if "循环轮次 R" in t:
        import re as _re
        m = _re.search(r"循环轮次 R(\d+)", t)
        r = int(m.group(1)) if m else 1
        return ("text", json.dumps(BUILDER_SEQ[min(r, len(BUILDER_SEQ)) - 1], ensure_ascii=False))
    if "工作流设计助手" in t:
        # 工作流草稿：返回严格 JSON（带默认值占位符，便于验证 {参数=默认值} 解析）
        return ("text", json.dumps({
            "name": "销售数据区域汇总报告",
            "description": "读取工作区销售表，按区域汇总并生成图表报告",
            "params": ["文件", "区域字段"],
            "steps": [
                "读取工作区里的 {文件=销售表.xlsx}",
                "按 {区域字段=区域} 汇总并写出分析脚本",
                "生成一份带图表的 pptx 报告，并说明文件路径",
            ],
        }, ensure_ascii=False))
    if "你负责压缩对话历史" in t:
        return ("text",
                "【目标与约束】\n- 用户在测试长对话与工具调用，要求保留关键文件路径、结论与下一步。\n"
                "【已完成与结论】\n- 已读取 hello.txt 与 big.txt，确认含 BIGLINE 数据；各轮回复正常。\n"
                "【文件与产物】\n- hello.txt（工作区）；big.txt（工作区，含 BIGLINE）。\n"
                "【未完成与下一步】\n- 等待用户继续提出需求。\n"
                "【工具调用要点】\n- fs_read(hello.txt) → 成功：读取到文本；python_exec → 成功：输出 A/B 大段文本。\n"
                "补充说明：" + "摘要保持精炼并保留关键事实。" * 20)
    if "并发测试" in t:
        return ("text", "并发等待。" + "慢速输出" * 900)
    if "长文回复" in t:
        return ("text", "这是长文回复。" + "数据填充" * 700)
    if "大用量测试" in t:
        return ("text", "这是大用量测试回复。")
    if "多工具循环" in t:
        seq = [
            ("tool", "python_exec", {"code": "print('A' * 9000)"}),
            ("tool", "python_exec", {"code": "print('B' * 9000)"}),
            ("text", "多工具循环完成。"),
        ]
        return seq[min(tools_after, len(seq) - 1)]
    if "sales.xlsx" in t:
        seq = [
            ("tool", "fs_list", {"path": "."}),
            ("tool", "fs_read", {"path": "sales.xlsx"}),
            ("tool", "python_exec", {"code": "import openpyxl, json\nwb=openpyxl.load_workbook('sales.xlsx', data_only=True)\nws=wb.active\nrows=list(ws.iter_rows(values_only=True))\nhead=rows[0]; data=rows[1:]\nidx={h:i for i,h in enumerate(head)}\ntot={}\nfor r in data:\n    reg=r[idx['区域']]; tot[reg]=tot.get(reg,0)+float(r[idx['销售额']])\nprint(json.dumps(tot, ensure_ascii=False))"}),
            ("tool", "create_artifact", {"kind": "pptx", "path": "reports/区域销售汇总.pptx", "title": "区域销售汇总", "spec": PPTX_SPEC}),
            ("text", "已经完成：读取了工作区里的 `sales.xlsx`，用 Python 按区域汇总了销售额（华东 20,000 / 华北 16,000 / 华南 26,000），并生成了带图表的演示文稿 `reports/区域销售汇总.pptx`。你可以在工具卡片上点「预览」直接查看效果。"),
        ]
        return seq[min(tools_after, len(seq) - 1)]
    if "覆盖测试" in t or "拒绝测试" in t:
        seq = [
            ("tool", "fs_write", {"path": "notes/test.txt", "content": "hello2\nsecond line\n", "mode": "overwrite"}),
            ("text", "写入流程结束，以上是工具返回的结果。"),
        ]
        return seq[min(tools_after, len(seq) - 1)]
    if "执行验证验收" in t:
        # M3：启动记事本 → 读真实 UIA 树 → 用实测的窗口标题关键词与元素名调用 task_verify（一轮内完成）
        if tools_after == 0:
            return ("tool", "app_launch", {"target": "notepad", "wait_seconds": 10})
        if tools_after == 1:
            return ("tool", "desktop_ui_tree", {"app": "Notepad"})
        title_v, elem_v = _tree_from_msgs(msgs)
        seq = [
            ("tool", "task_verify", {"kind": "window_title_contains", "value": title_v, "timeout": 2.0}),
            ("tool", "task_verify", {"kind": "window_title_contains", "value": "绝不存在的窗口标题XYZ", "timeout": 0.5}),
            ("tool", "task_verify", {"kind": "ui_contains", "window": "Notepad", "value": elem_v, "timeout": 2.0}),
            ("text", "执行验证验收完成。"),
        ]
        return seq[min(tools_after - 2, len(seq) - 1)]
    if "应用启动审批验收" in t:
        seq = [
            ("tool", "app_launch", {"target": r"C://Windows//System32//notepad.exe", "wait_seconds": 10}),
            ("text", "应用启动审批验收完成。"),
        ]
        return seq[min(tools_after, len(seq) - 1)]
    if "应用启动验收" in t:
        seq = [
            ("tool", "app_launch", {"target": "notepad", "wait_seconds": 10}),
            ("tool", "app_launch", {"target": "no_such_app_acceptance_xyz"}),
            ("tool", "app_launch", {"target": "notepad", "url": "https://example.com"}),
            ("tool", "app_launch", {"target": "cmd"}),
            ("text", "应用启动验收完成。"),
        ]
        return seq[min(tools_after, len(seq) - 1)]
    if "桌面测试" in t:
        seq = [
            ("tool", "desktop_ui_tree", {}),
            ("tool", "desktop_screenshot", {"note": "冒烟测试"}),
            ("tool", "desktop_input", {"action": "click", "x": 500, "y": 500}),
            ("tool", "desktop_window", {"action": "list"}),
            ("text", "桌面测试完成：读取了窗口树、截了屏、点击被用户拒绝（符合预期）、列出了窗口。"),
        ]
        return seq[min(tools_after, len(seq) - 1)]
    if "计划测试" in t:
        seq = [
            ("tool", "plan_task", {"goal": "测试计划流程", "steps": ["第一步：读取 sales.xlsx", "第二步：生成一个文档"]}),
            ("tool", "update_plan", {"step_index": 1, "status": "doing"}),
            ("tool", "update_plan", {"step_index": 1, "status": "done", "note": "已读取 sales.xlsx"}),
            ("tool", "update_plan", {"step_index": 2, "status": "failed", "note": "模拟失败：原方案不可行", "revise": ["第二步（已调整）：改用最小方式完成"]}),
            ("tool", "update_plan", {"step_index": 3, "status": "doing"}),
            ("tool", "update_plan", {"step_index": 3, "status": "done", "note": "调整后完成"}),
            ("text", "计划已全部完成。"),
        ]
        return seq[min(tools_after, len(seq) - 1)]
    if "读取工作区文件" in t:
        seq = [
            ("tool", "fs_read", {"path": "hello.txt"}),
            ("text", "已读取 hello.txt。"),
        ]
        return seq[min(tools_after, len(seq) - 1)]
    if "生成 xlsx 验收" in t:
        seq = [
            ("tool", "create_artifact", {"kind": "xlsx", "path": "reports/验收表.xlsx", "title": "验收表",
                                         "spec": {"title": "验收表", "sheets": [{"name": "汇总", "headers": ["项目", "数值"], "rows": [["A", 1], ["B", 2]]}]}}),
            ("text", "已生成 xlsx。"),
        ]
        return seq[min(tools_after, len(seq) - 1)]
    if "执行 ls 验收" in t:
        seq = [
            ("tool", "shell_exec", {"command": "python --version", "cwd": "."}),
            ("text", "命令流程结束。"),
        ]
        return seq[min(tools_after, len(seq) - 1)]
    if "计划带工具" in t:
        seq = [
            ("tool", "plan_task", {"goal": "带工具的验收计划", "steps": [
                {"text": "读取 hello.txt 内容", "tool": "fs_read"},
                {"text": "生成一份 xlsx 报告", "tool": "create_artifact"},
            ]}),
            ("tool", "update_plan", {"step_index": 1, "status": "doing"}),
            ("tool", "update_plan", {"step_index": 1, "status": "done", "note": "已读取 hello.txt"}),
            ("tool", "update_plan", {"step_index": 2, "status": "failed", "note": "模拟失败", "revise": [
                {"text": "改用文本方式记录结果", "tool": "fs_write"},
            ]}),
            ("tool", "update_plan", {"step_index": 3, "status": "doing"}),
            ("tool", "update_plan", {"step_index": 3, "status": "done", "note": "完成"}),
            ("text", "带工具的计划已全部完成。"),
        ]
        return seq[min(tools_after, len(seq) - 1)]
    if "浏览器打开" in t:
        seq = [
            ("tool", "browser_open", {"url": "https://example.com/"}),
            ("text", "浏览器流程结束。"),
        ]
        return seq[min(tools_after, len(seq) - 1)]
    if "禁用工具测试" in t:
        seq = [
            ("tool", "calculator", {"expression": "1+1"}),
            ("text", "工具不可用测试结束。"),
        ]
        return seq[min(tools_after, len(seq) - 1)]
    if "强制工具" in t:
        # 指令 "强制工具:<name>:<json>" → 直接尝试调用指定工具（用于验证未开启工具不会被执行）
        import re as _re
        m = _re.search(r"强制工具:([a-z_]+):(\{.*\})", t)
        if m:
            seq = [
                ("tool", m.group(1), json.loads(m.group(2))),
                ("text", "强制工具测试结束。"),
            ]
            return seq[min(tools_after, len(seq) - 1)]
    if "危险命令" in t:
        seq = [
            ("tool", "shell_exec", {"command": "rm -rf .", "cwd": "."}),
            ("text", "这条命令被拒绝了，没有执行。"),
        ]
        return seq[min(tools_after, len(seq) - 1)]
    if "命令测试" in t:
        seq = [
            ("tool", "shell_exec", {"command": "python -c \"print('hello from shell', 6*7)\"", "cwd": "."}),
            ("text", "命令执行流程结束。"),
        ]
        return seq[min(tools_after, len(seq) - 1)]
    if "超长输出" in t:
        seq = [
            ("tool", "python_exec", {"code": "print('A' * 7000)"}),
            ("text", "超长输出测试完成。"),
        ]
        return seq[min(tools_after, len(seq) - 1)]
    if "大文件" in t:
        seq = [
            ("tool", "fs_read", {"path": "big.txt"}),
            ("text", "大文件读取完成。"),
        ]
        return seq[min(tools_after, len(seq) - 1)]
    if "重复读取" in t:
        seq = [
            ("tool", "fs_read", {"path": "notes/test.txt"}),
            ("tool", "fs_read", {"path": "notes/test.txt"}),
            ("text", "重复读取测试完成。"),
        ]
        return seq[min(tools_after, len(seq) - 1)]
    if "慢步骤" in t:
        seq = [
            ("tool", "python_exec", {"code": "import time\ntime.sleep(8)\nprint('slow done')"}),
            ("text", "慢步骤流程结束。"),
        ]
        return seq[min(tools_after, len(seq) - 1)]
    if "新建文件2" in t:
        seq = [
            ("tool", "fs_write", {"path": "notes/remember2.txt", "content": "second create", "mode": "auto"}),
            ("text", "第二个文件已新建。"),
        ]
        return seq[min(tools_after, len(seq) - 1)]
    if "新建文件" in t:
        seq = [
            ("tool", "fs_write", {"path": "notes/remember1.txt", "content": "first create", "mode": "auto"}),
            ("text", "文件已新建。"),
        ]
        return seq[min(tools_after, len(seq) - 1)]
    if "联网" in t:
        seq = [
            ("tool", "http_request", {"url": "https://example.com/", "method": "GET"}),
            ("text", "联网流程结束。"),
        ]
        return seq[min(tools_after, len(seq) - 1)]
    if "记住" in t:
        seq = [
            ("tool", "remember", {"content": "用户偏好简洁的中文回答", "kind": "preference"}),
            ("text", "好的，我记住了：你偏好简洁的中文回答。"),
        ]
        return seq[min(tools_after, len(seq) - 1)]
    if "年假" in t:
        return ("text", "根据知识库，工作满一年可享受 5 天年假 [1]。")
    if "长对话" in t:
        return ("text", "这是长对话测试回复。" + "内容填充" * 120)
    if "代码测试" in t:
        return ("text", "先看这段示例代码：\n\n```python\ndef add(a, b):\n    \"\"\"求和\"\"\"\n    return a + b\n\nprint(add(1, 2))\n```\n\n运行结果是 `3`。")
    if "长内容测试" in t:
        body = "好的，下面是一段用于验证流式渐显的较长回答。\n\n- 第一点：内容会逐步平滑出现，而不是整段突然跳出。\n- 第二点：生成过程中回答区域保持柔和描边，末尾带闪烁光标。\n- 第三点：复制、引用等操作在生成结束后出现。\n\n" + "这是一段用于测试文字逐段显现效果的中文说明，包含标点、数字 123 与 English words。 " * 8
        return ("text", body)
    return ("text", "收到：" + t[:40])


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _vec_for(self, text: str) -> list[float]:
        """确定性伪向量：内容相同 → 向量相同；前缀相同 → 前几个维度强相关。
        用来测试混合检索的融合链路（语义相似性是模拟的）。"""
        import hashlib

        out = []
        for i in range(16):
            h = hashlib.md5(f"{i}:{text[:8]}".encode("utf-8")).digest()
            out.extend(b / 255.0 for b in h)
        norm = sum(x * x for x in out) ** 0.5 or 1.0
        return [round(x / norm, 6) for x in out]

    def do_GET(self):
        if self.path.rstrip("/").endswith("/models"):
            body = {"object": "list", "data": [{"id": "mock-model", "object": "model"}]}
            payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return
        self.send_response(404)
        self.end_headers()

    def do_POST(self):
        if "/embeddings" in self.path:
            n = int(self.headers.get("Content-Length", 0) or 0)
            body = json.loads(self.rfile.read(n) or b"{}")
            items = body.get("input") or []
            if isinstance(items, str):
                items = [items]
            data = [{"object": "embedding", "index": i, "embedding": self._vec_for(str(t))} for i, t in enumerate(items)]
            payload = json.dumps(
                {"object": "list", "data": data, "model": body.get("model", "mock-embed"), "usage": {"prompt_tokens": 1, "total_tokens": 1}},
                ensure_ascii=False,
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            self.close_connection = True
            return
        n = int(self.headers.get("Content-Length", 0) or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        msgs = body.get("messages") or []
        try:
            tool_names = []
            for t in body.get("tools") or []:
                fn = (t or {}).get("function") or {}
                if fn.get("name"):
                    tool_names.append(fn["name"])
            if LOG:
                with open(LOG, "a", encoding="utf-8") as f:
                    f.write(json.dumps({"model": body.get("model"), "messages": msgs, "tools": tool_names,
                                        "tool_defs": body.get("tools") or []}, ensure_ascii=False)[:400000] + "\n")
        except Exception:
            pass
        last_user = -1
        for i, m in enumerate(msgs):
            if m.get("role") == "user":
                last_user = i
        text = msgs[last_user].get("content", "") if last_user >= 0 else ""
        if isinstance(text, list):
            text = " ".join(str(p.get("text", "")) for p in text if isinstance(p, dict))
        tools_after = sum(1 for m in msgs[last_user + 1:] if m.get("role") == "tool")
        res = plan_for(text, tools_after, msgs)
        kind = res[0]
        tool_name = res[1] if kind == 'tool' else None
        payload = res[2] if kind == 'tool' else res[1]

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()
        base = {"id": "chatcmpl-mock", "object": "chat.completion.chunk", "created": int(time.time()), "model": body.get("model", "mock")}

        def send(obj):
            self.wfile.write(b"data: " + json.dumps(obj, ensure_ascii=False).encode("utf-8") + b"\n\n")
            self.wfile.flush()

        def delta(d, finish=None):
            send({**base, "choices": [{"index": 0, "delta": d, "finish_reason": finish}]})

        def usage(p=100, c=30):
            send({**base, "choices": [], "usage": {"prompt_tokens": p, "completion_tokens": c, "total_tokens": p + c}})

        real_usage = "大用量测试" in text
        if real_usage:
            all_chars = sum(len(json.dumps(m, ensure_ascii=False)) for m in msgs)
            up, uc = int(all_chars * 1.15), 40
        else:
            up, uc = None, None

        if kind == "tool":
            args = json.dumps(payload, ensure_ascii=False)
            delta({"role": "assistant", "content": ""})
            delta({"tool_calls": [{"index": 0, "id": f"call_{tools_after + 1}", "type": "function",
                                   "function": {"name": tool_name, "arguments": args[: max(1, len(args) // 2)]}}]})
            delta({"tool_calls": [{"index": 0, "function": {"arguments": args[max(1, len(args) // 2):]}}]})
            delta({}, "tool_calls")
            usage(up if up else 120, uc if uc else 25)
        else:
            delta({"role": "assistant", "content": ""})
            step = 24
            for i in range(0, len(payload), step):
                delta({"content": payload[i:i + step]})
                time.sleep(0.01)
            delta({}, "stop")
            usage(up if up else 150, uc if uc else 60)
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()
        self.close_connection = True


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8199
    ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()
