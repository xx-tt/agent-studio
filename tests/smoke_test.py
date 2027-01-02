"""仓库自带的接口冒烟 + mock 端到端测试（无需真实模型 API Key、无需联网）。

运行（用后端虚拟环境的 Python）：
    backend\\.venv\\Scripts\\python.exe tests\\smoke_test.py

覆盖：
  - 健康检查 / 会话新建、重命名、消息分页
  - 对话流式输出（mock 模型）
  - 同会话并发发送返回 409
  - 写文件审批（approval → approve → 落盘 → 审计）
  - 工具开关与 /tools/{name}/run
  - 模型配置增删改、默认配置兜底、测试失败时的友好错误
  - 工作流运行 / step_index 夹取 / 取消幂等
  - 知识库上传、检索、删除
  - shell 白名单校验
  - 会话删除后消息与相关记录清理
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
PY = Path(sys.executable)
MOCK = ROOT / "tests" / "mock_llm.py"

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, cond: bool, extra: str = "") -> None:
    RESULTS.append((name, bool(cond), extra))
    print(("PASS " if cond else "FAIL ") + name + (f" :: {extra}" if extra and not cond else ""))


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_health(base: str, proc: subprocess.Popen, timeout: float = 30.0) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        if proc.poll() is not None:
            return False
        try:
            if httpx.get(base + "/api/health", timeout=2).status_code == 200:
                return True
        except Exception:
            pass
        time.sleep(0.25)
    return False


def parse_sse(lines):
    event = "message"
    data = ""
    for line in lines:
        if line.startswith("event:"):
            event = line[6:].strip()
        elif line.startswith("data:"):
            data += line[5:].strip()
        elif line == "":
            if data:
                try:
                    yield event, json.loads(data)
                except Exception:
                    pass
            event, data = "message", ""
    if data:
        try:
            yield event, json.loads(data)
        except Exception:
            pass


def stream_chat(client: httpx.Client, session_id: str, content: str, on_event=None, attachments=None, extra=None):
    events = []
    body = {"content": content, "attachments": attachments or []}
    if extra:
        body.update(extra)
    with client.stream("POST", f"/api/sessions/{session_id}/chat", json=body, timeout=90) as res:
        if res.status_code != 200:
            return res.status_code, events
        for ev, payload in parse_sse(res.iter_lines()):
            events.append((ev, payload))
            if on_event:
                on_event(ev, payload)
    return 200, events


def win_pids(image_name: str) -> set[int]:
    """按进程映像名查当前 PID 集合（Windows tasklist）；非 Windows 或失败返回空集。"""
    if sys.platform != "win32":
        return set()
    try:
        out = subprocess.run(
            ["tasklist", "/FI", f"IMAGENAME eq {image_name}", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            timeout=15,
        )
    except Exception:
        return set()
    pids: set[int] = set()
    for line in (out.stdout or "").splitlines():
        parts = [x.strip().strip('"') for x in line.split('","')]
        if len(parts) >= 2 and parts[0].lower() == image_name.lower():
            try:
                pids.add(int(parts[1]))
            except ValueError:
                pass
    return pids


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="agent_smoke_"))
    data_dir = tmp / "data"
    env = dict(os.environ)
    env["AGENT_DATA_DIR"] = str(data_dir)
    env.pop("AGENT_LAUNCH_TOKEN", None)

    mock_port = free_port()
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    mock_log = tmp / "mock_requests.jsonl"
    mock_env = dict(os.environ)
    mock_env["MOCK_LOG"] = str(mock_log)
    mock = subprocess.Popen([str(PY), str(MOCK), str(mock_port)], cwd=str(ROOT), env=mock_env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    env["AGENT_LLM_BASE_URL"] = f"http://127.0.0.1:{mock_port}/v1"
    env["AGENT_LLM_API_KEY"] = "test-key-smoke"
    env["AGENT_LLM_MODEL"] = "mock-model"
    server = subprocess.Popen(
        [str(PY), "server.py", "--port", str(port)],
        cwd=str(BACKEND),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    client = httpx.Client(base_url=base, timeout=60)
    try:
        if not wait_health(base, server):
            print("后端没有起来，无法继续测试")
            return 1
        check("健康检查", client.get("/api/health").status_code == 200)

        # ---------------- 会话 ----------------
        r = client.post("/api/sessions", json={"title": "冒烟测试"})
        check("新建会话", r.status_code == 201 and r.json()["title"] == "冒烟测试", r.text[:200])
        sid = r.json()["id"]
        r = client.patch(f"/api/sessions/{sid}", json={"title": "改名后的会话"})
        check("重命名会话", r.status_code == 200 and r.json()["title"] == "改名后的会话", r.text[:200])
        r = client.get("/api/sessions")
        check("会话列表包含新会话", any(s["id"] == sid for s in r.json()))

        # ---------------- 流式对话 ----------------
        code, events = stream_chat(client, sid, "你好")
        kinds = [e for e, _ in events]
        done = next((p for e, p in events if e == "done"), {})
        check("流式对话返回 200", code == 200)
        check("流式对话有 token 与 done", "token" in kinds and "done" in kinds, str(kinds[:12]))
        check("流式对话正常结束", bool(done.get("ok")), str(done)[:200])
        steps = [p for e, p in events if e == "step"]
        check("输出前有思考与回答步骤提示", any(s.get("phase") == "thinking" for s in steps)
              and any(s.get("phase") == "answer" for s in steps)
              and steps[0].get("label") == "正在思考…", str(steps)[:250])
        msgs = client.get(f"/api/sessions/{sid}/messages").json()
        check("消息落库（user + assistant）", len(msgs) >= 2 and msgs[-1]["role"] == "assistant" and "收到" in msgs[-1]["content"])
        page = client.get(f"/api/sessions/{sid}/messages?limit=1").json()
        check("消息分页 limit", len(page) == 1 and page[0]["id"] == msgs[-1]["id"])
        older = client.get(f"/api/sessions/{sid}/messages?limit=50&before={msgs[-1]['id']}").json()
        check("消息分页 before", all(m["id"] < msgs[-1]["id"] for m in older) and len(older) >= 1)

        # ---------------- 附件独立传递，不污染用户正文 ----------------
        att_path = "uploads/demo/简历.docx"
        code, _ = stream_chat(client, sid, "丰富这个简历", attachments=[
            {"path": att_path, "name": "简历.docx", "size": 443300}
        ])
        att_msgs = client.get(f"/api/sessions/{sid}/messages").json()
        user_with_att = next((m for m in att_msgs if m["role"] == "user" and m.get("content") == "丰富这个简历"), None)
        check("附件不拼进用户消息正文", code == 200 and user_with_att is not None
              and "[用户上传的附件" not in user_with_att["content"], str(att_msgs)[:300])
        check("用户消息带轻量附件清单", bool(user_with_att and user_with_att.get("attachments") == [
            {"path": att_path, "name": "简历.docx", "size": 443300}
        ]), str(user_with_att)[:240])
        try:
            req = json.loads(mock_log.read_text(encoding="utf-8").strip().splitlines()[-1])
            lc = req.get("messages") or []
            sys_txt = "\n".join(str(m.get("content") or "") for m in lc if m.get("role") == "system")
            user_txts = [str(m.get("content") or "") for m in lc if m.get("role") == "user"]
            check("附件路径仅作为后台上下文传给模型", att_path in sys_txt and "丰富这个简历" in user_txts
                  and not any(att_path in u for u in user_txts), str(lc)[:300])
        except (OSError, ValueError, IndexError):
            check("附件路径仅作为后台上下文传给模型", False, "mock 日志不存在")

        # ---------------- 并发保护 ----------------
        other = httpx.Client(base_url=base, timeout=90)
        result = {}

        def run_long():
            result["code"], result["events"] = stream_chat(other, sid, "并发测试")

        t = threading.Thread(target=run_long)
        t.start()
        time.sleep(0.35)
        r2 = client.post(f"/api/sessions/{sid}/chat", json={"content": "并发第二条"})
        check("同会话并发发送返回 409", r2.status_code == 409, f"{r2.status_code} {r2.text[:120]}")
        t.join(timeout=60)
        other.close()
        check("长回复流正常完成", result.get("code") == 200 and any(e == "done" for e, _ in result.get("events", [])))

        # ---------------- 写文件审批（覆盖已有文件属高风险，必须先弹确认） ----------------
        seed = data_dir / "workspace" / "notes" / "test.txt"
        seed.parent.mkdir(parents=True, exist_ok=True)
        seed.write_text("hello1\n", encoding="utf-8")
        approved = {"n": 0}

        def on_event(ev, payload):
            if ev == "approval" and approved["n"] == 0:
                approved["n"] += 1
                ap = payload.get("payload", {})
                # payload 里带审批 id
                ap_id = payload.get("id")
                if ap_id:
                    with httpx.Client(base_url=base, timeout=30) as c2:
                        c2.post(f"/api/approvals/{ap_id}", json={"decision": "approve"})

        code, events = stream_chat(client, sid, "覆盖测试", on_event=on_event)
        ev_kinds = [e for e, _ in events]
        check("审批事件出现", "approval" in ev_kinds and approved["n"] == 1, str(ev_kinds)[:200])
        tool_results = [p for e, p in events if e == "tool_result"]
        check("写入工具执行成功", bool(tool_results) and not tool_results[-1].get("error"), str(tool_results)[:200])
        tool_steps = [p for e, p in events if e == "step"]
        check("调用工具与执行操作有步骤提示", any(s.get("phase") == "tool_call" and "正在调用" in s.get("label", "") for s in tool_steps)
              and any(s.get("phase") == "tool_result" and "已执行" in s.get("label", "") for s in tool_steps)
              and any(s.get("phase") == "approval" for s in tool_steps), str(tool_steps)[:300])
        target = data_dir / "workspace" / "notes" / "test.txt"
        check("文件已写入工作区", target.is_file() and "hello2" in target.read_text(encoding="utf-8"))
        audit = client.get("/api/audit?tool=fs_write").json()
        check("审计记录包含 fs_write", any(a["tool"] == "fs_write" for a in audit), str(audit)[:200])
        changes = client.get("/api/changes?active=true").json()
        check("改动记录可撤销", any(c["path"].endswith("notes/test.txt") for c in changes))
        if changes:
            r = client.post(f"/api/changes/{changes[0]['id']}/rollback", json={})
            check("撤销改动", r.status_code == 200)

        # ---------------- 产物生成与删除 ----------------
        approved["n"] = 0
        code, events = stream_chat(client, sid, "生成 xlsx 验收", on_event=on_event)
        check("低风险新建产物不再弹审批", "approval" not in [e for e, _ in events], str([e for e, _ in events])[:200])
        arts = client.get("/api/artifacts").json()
        art = next((a for a in arts if "验收表" in (a.get("title") or "") or "验收表" in (a.get("path") or "")), None)
        check("产物生成并登记", code == 200 and art is not None, str(arts)[:200])
        panel = client.get("/api/files/panel").json()
        check(
            "文件侧栏聚合接口返回上传与产物",
            isinstance(panel.get("uploads"), list) and art is not None
            and any(x.get("path") == art.get("path") for x in panel.get("artifacts", [])),
            str(panel)[:240],
        )
        # ---------------- 文件侧栏快捷管理：重命名 / 副本 / 回收站 ----------------
        up = client.post(
            "/api/workspace/upload",
            files={"file": ("panel_demo.txt", b"panel-demo-content")},
            data={"path": "uploads/panel_demo.txt"},
        )
        check("上传侧栏演示文件", up.status_code == 201, up.text[:160])
        demo = data_dir / "workspace" / "uploads" / "panel_demo.txt"
        check("演示文件落盘", demo.is_file())
        r = client.post("/api/files/rename", json={"path": str(demo), "name": "panel_renamed.txt"})
        renamed = data_dir / "workspace" / "uploads" / "panel_renamed.txt"
        check("快捷重命名成功", r.status_code == 200 and renamed.is_file() and not demo.exists(), r.text[:160])
        r = client.post("/api/files/rename", json={"path": str(renamed), "name": "../escape.txt"})
        check("非法重命名被拒绝", r.status_code == 400, r.text[:160])
        r = client.post("/api/files/duplicate", json={"path": str(renamed)})
        dup = data_dir / "workspace" / "uploads" / "panel_renamed-副本.txt"
        check("快捷复制副本成功", r.status_code == 200 and dup.is_file(), r.text[:160])
        r = client.post("/api/files/trash", json={"path": str(dup)})
        tid = r.json().get("id") if r.status_code == 200 else ""
        check("快捷删除移入回收站", r.status_code == 200 and not dup.exists() and tid, r.text[:160])
        check("回收站列出条目", any(t["id"] == tid for t in client.get("/api/files/trash").json()["items"]))
        r = client.post(f"/api/files/trash/{tid}/restore")
        check("回收站一键恢复", r.status_code == 200 and dup.is_file(), r.text[:160])
        r = client.post("/api/files/trash", json={"path": str(dup)})
        tid2 = r.json().get("id") if r.status_code == 200 else ""
        r = client.delete(f"/api/files/trash/{tid2}")
        check("回收站彻底删除", r.status_code == 200 and not dup.exists() and not any(t["id"] == tid2 for t in client.get("/api/files/trash").json()["items"]), r.text[:160])
        r = client.post("/api/files/trash", json={"path": str(tmp / "outside.txt")})
        check("工作区外文件禁止删除", r.status_code == 403, r.text[:160])

        if art:
            saved = data_dir / "workspace" / "reports" / "验收表.xlsx"
            check("产物文件落盘", saved.is_file())
            r = client.get(f"/api/artifacts/{art['id']}/preview")
            check("产物预览接口可用", r.status_code == 200 and r.json().get("exists") is True, r.text[:160])
            r = client.delete(f"/api/artifacts/{art['id']}")
            check("删除产物记录与文件", r.status_code == 200 and r.json().get("file_removed") is True and not saved.exists(), r.text[:160])

        # ---------------- 工具开关 / 试跑 ----------------
        r = client.patch("/api/tools/calculator", json={"enabled": False})
        check("关闭工具", r.status_code == 200 and r.json()["enabled"] is False)
        r = client.post("/api/tools/calculator/run", json={"args": {"expression": "1+1"}})
        check("关闭后试跑被拒绝", r.status_code == 400, f"{r.status_code} {r.text[:120]}")
        client.patch("/api/tools/calculator", json={"enabled": True})
        r = client.post("/api/tools/calculator/run", json={"args": {"expression": "1+1"}})
        check("开启后试跑计算器", r.status_code == 200 and r.json().get("ok") is True, r.text[:200])

        # ---------------- 本地视觉工具：vision_emotion（表情识别，离线小模型接入） ----------------
        tools_v = client.get("/api/tools").json()
        vis_item = next((t for t in tools_v if t["name"] == "vision_emotion"), None)
        check(
            "视觉表情工具已注册且默认开启",
            bool(vis_item) and vis_item.get("category") == "vision" and vis_item.get("enabled") is True,
            str(vis_item)[:160],
        )
        uploads_dir = data_dir / "workspace" / "uploads"
        uploads_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / "tests" / "assets" / "vision" / "happy.jpg", uploads_dir / "smoke_happy.jpg")
        r = client.post("/api/tools/vision_emotion/run", json={"args": {"image": "uploads/smoke_happy.jpg", "save_annotated": True}})
        try:
            ve = json.loads(r.json().get("output") or "{}")
        except Exception:
            ve = {}
        faces = (ve.get("data") or {}).get("faces") or []
        check(
            "表情识别：本地模型识别人脸为开心",
            r.status_code == 200 and ve.get("ok") is True and len(faces) >= 1 and faces[0].get("emotion_cn") == "开心",
            str(ve)[:220],
        )
        ann = (ve.get("data") or {}).get("annotated") or ""
        check("表情识别：标注图保存到工作区", bool(ann) and (data_dir / "workspace" / ann).is_file(), ann)
        r = client.post("/api/tools/vision_emotion/run", json={"args": {"image": "../../secret.key"}})
        try:
            ve2 = json.loads(r.json().get("output") or "{}")
        except Exception:
            ve2 = {}
        check("表情识别：越界路径被拦截", ve2.get("ok") is False and ve2.get("code") == "path_denied", str(ve2)[:200])
        r = client.post("/api/tools/python_exec/run", json={"args": {"code": (
            "from pathlib import Path\n"
            "p = Path('uploads/_smoke_py_check.txt')\n"
            "p.parent.mkdir(exist_ok=True)\n"
            "p.write_text('ok', encoding='utf-8')\n"
            "print('py_ok', p.exists())\n"
            "p.unlink()\n"
        )}})
        try:
            py_env = json.loads(r.json().get("output") or "{}")
        except Exception:
            py_env = {}
        check(
            "Python 代码执行含写文件直接运行（不弹审批）",
            r.status_code == 200 and py_env.get("ok") is True and "py_ok True" in str(py_env.get("data", {}).get("stdout", "")),
            f"{r.status_code} {r.text[:220]}",
        )
        # ---------------- 连续 Python 循环保护返回合法节点状态（独立会话，不污染后续工作流用例） ----------------
        guard_sid = client.post("/api/sessions", json={"title": "循环保护验收"}).json()["id"]
        code, guard_events = stream_chat(client, guard_sid, "连续代码保护验收")
        guard_err = next((p.get("message", "") for e, p in guard_events if e == "error"), "")
        guard_out = [str(p.get("output", "")) for e, p in guard_events if e == "tool_result"]
        check(
            "连续代码保护不报 INVALID_GRAPH_NODE_RETURN_VALUE",
            code == 200 and not guard_err and "loop_guard" in " ".join(guard_out),
            f"{guard_err or ''} {guard_out[-2:]}",
        )

        # ---------------- 编辑已有 Word ----------------
        from docx import Document as DocxDocument

        src = data_dir / "workspace" / "resume" / "测试简历.docx"
        src.parent.mkdir(parents=True, exist_ok=True)
        d0 = DocxDocument()
        d0.add_paragraph("姓名：张三")
        d0.add_paragraph("项目经历：A 项目")
        d0.save(str(src))
        r = client.post("/api/tools/docx_edit/run", json={"args": {
            "path": "resume/测试简历.docx",
            "operations": [
                {"action": "replace", "find": "姓名：张三", "text": "姓名：李四"},
                {"action": "insert_after", "find": "项目经历：A 项目", "text": "项目经历：B 项目"},
            ],
        }})
        try:
            de = json.loads(r.json().get("output") or "{}")
        except Exception:
            de = {}
        edited = data_dir / "workspace" / "resume" / "测试简历-已修改.docx"
        texts = [p.text for p in DocxDocument(str(edited)).paragraphs] if edited.exists() else []
        check(
            "docx_edit 一次改完 Word 且保留原文件",
            r.status_code == 200 and de.get("ok") is True
            and "姓名：李四" in texts and "项目经历：B 项目" in texts
            and "姓名：张三" in [p.text for p in DocxDocument(str(src)).paragraphs]
            and bool(de.get("data", {}).get("preview", {}).get("id")),
            f"{r.status_code} {r.text[:260]} {texts}",
        )

        # ---------------- 真实文件预览：按磁盘 docx 还原字号 / 加粗 / 颜色 / 表格 ----------------
        from docx.shared import Pt, RGBColor

        styled = data_dir / "workspace" / "resume" / "样式简历.docx"
        sd = DocxDocument()
        hp = sd.add_paragraph("姓名：王五")
        hr = hp.runs[0]
        hr.bold = True
        hr.font.size = Pt(16)
        hr.font.color.rgb = RGBColor(0x1A, 0x4D, 0x8F)
        hr.font.name = "宋体"
        sd.add_paragraph("项目经历：样式保留测试")
        st = sd.add_table(rows=1, cols=2)
        st.cell(0, 0).text = "技能"
        st.cell(0, 1).text = "Python"
        sd.save(str(styled))
        rs = client.post("/api/tools/docx_edit/run", json={"args": {
            "path": "resume/样式简历.docx",
            "operations": [{"action": "replace", "find": "姓名：王五", "text": "姓名：赵六"}],
        }})
        try:
            ds = json.loads(rs.json().get("output") or "{}")
        except Exception:
            ds = {}
        pid = (ds.get("data") or {}).get("preview", {}).get("id")
        styled_out = data_dir / "workspace" / "resume" / "样式简历-已修改.docx"
        pv = client.get(f"/api/artifacts/{pid}/preview").json() if pid else {}
        phtml = pv.get("html") or ""
        check(
            "产物真实预览保留原字号/加粗/颜色/表格",
            pv.get("real_preview") is True
            and "font-size:16pt" in phtml and "font-weight:700" in phtml
            and "color:#1A4D8F" in phtml and "<table" in phtml and "姓名：赵六" in phtml,
            str({k: pv.get(k) for k in ("real_preview", "mode", "exists")})[:200],
        )
        fp = client.get("/api/files/preview", params={"path": str(styled_out)}).json()
        check(
            "侧栏任意文件也可真实预览",
            fp.get("real_preview") is True and "font-size:16pt" in (fp.get("html") or "") and "<table" in (fp.get("html") or ""),
            str({k: fp.get(k) for k in ("real_preview", "mode", "exists")})[:200],
        )
        check("工作区外文件禁止预览", client.get("/api/files/preview", params={"path": str(tmp / "outside.txt")}).status_code == 403)

        # 查重 + 自动另存新版本（不覆盖上一版）
        r2 = client.post("/api/tools/docx_edit/run", json={"args": {
            "path": "resume/测试简历.docx",
            "operations": [
                {"action": "insert_after", "find": "项目经历：A 项目",
                 "text": "姓名：张三\n技术要点：新增一条\n技术要点：新增一条"},
            ],
        }})
        try:
            de2 = json.loads(r2.json().get("output") or "{}")
        except Exception:
            de2 = {}
        v2 = data_dir / "workspace" / "resume" / "测试简历-已修改-v2.docx"
        v2_texts = [p.text for p in DocxDocument(str(v2)).paragraphs] if v2.exists() else []
        skipped = de2.get("data", {}).get("skipped_duplicates", [])
        check(
            "docx_edit 自动跳过重复段落并另存 v2 不覆盖 v1",
            r2.status_code == 200 and de2.get("ok") is True
            and de2.get("data", {}).get("path") == "resume/测试简历-已修改-v2.docx"
            and "姓名：张三" in skipped and "技术要点：新增一条" in skipped
            and v2_texts.count("姓名：张三") == 1 and v2_texts.count("技术要点：新增一条") == 1
            and "技术要点：新增一条" not in texts,
            f"{r2.status_code} {str(de2)[:300]} {v2_texts}",
        )

        # ---------------- 模型配置 ----------------
        cfg1 = client.post("/api/model-configs", json={
            "name": "A", "base_url": f"http://127.0.0.1:{mock_port}/v1", "api_key": "sk-secret-123456",
            "model": "mock-model", "is_default": False,
        })
        cfg2 = client.post("/api/model-configs", json={
            "name": "B", "base_url": "http://127.0.0.1:1/v1", "api_key": "sk-another-654321",
            "model": "bad-model", "is_default": True,
        })
        check("创建两个模型配置", cfg1.status_code == 201 and cfg2.status_code == 201)
        id1, id2 = cfg1.json()["id"], cfg2.json()["id"]
        r = client.put(f"/api/model-configs/{id1}", json={"name": "A2", "api_key": "", "model": "mock-model"})
        check("编辑模型配置（空 Key 不改）", r.status_code == 200 and r.json()["name"] == "A2" and r.json()["has_key"])
        r = client.post(f"/api/model-configs/{id2}/test")
        body = r.json()
        check("测试失败返回友好提示", r.status_code == 200 and body.get("ok") is False and "sk-another" not in body.get("error", ""), str(body)[:200])
        client.delete(f"/api/model-configs/{id2}")
        left = client.get("/api/model-configs").json()
        check("删除默认配置后自动兜底为默认", any(c["id"] == id1 and c["is_default"] for c in left), str(left)[:200])

        # ---------------- 工作流 ----------------
        wf = client.post("/api/workflows", json={
            "name": "冒烟工作流", "description": "", "params": ["who"],
            "steps": ["问候 {who}", "第二步"], "tools": [], "graph": {},
        })
        check("创建工作流", wf.status_code == 201, wf.text[:200])
        wid = wf.json()["id"]
        run = client.post(f"/api/workflows/{wid}/run", json={"params": {"who": "世界"}})
        check("运行工作流生成会话", run.status_code == 200 and run.json()["run"]["total"] == 2, run.text[:200])
        rid = run.json()["run"]["id"]
        r = client.post(f"/api/workflow-runs/{rid}/advance", json={"step_index": 999})
        check("advance 夹取到总步数并完成", r.json()["run"]["step_index"] == 2 and r.json()["run"]["status"] == "done")
        r = client.post(f"/api/workflow-runs/{rid}/cancel", json={})
        check("已完成的运行取消保持 done", r.json()["run"]["status"] == "done")

        # 工作流草稿（模型归纳）+ 参数默认值 + 步骤上下文包装
        r = client.post("/api/workflows/draft", json={"session_id": sid})
        draft = r.json() if r.status_code == 200 else {}
        check(
            "工作流草稿由模型归纳",
            r.status_code == 200 and draft.get("source") == "model" and len(draft.get("steps", [])) >= 3
            and draft.get("name") and "文件" in draft.get("params", []),
            str(draft)[:240],
        )
        check("草稿保留默认值占位符", any("{文件=销售表.xlsx}" in s for s in draft.get("steps", [])), str(draft)[:240])

        wf2 = client.post("/api/workflows", json={
            "name": "带默认值的工作流", "description": "读取销售表并出报告", "params": [],
            "steps": ["读取 {文件=销售表.xlsx}", "汇总 {区域字段=区域} 并生成报告"], "tools": ["fs_read"], "graph": {},
        })
        wf2j = wf2.json() if wf2.status_code == 201 else {}
        check(
            "创建时自动识别参数并记录默认值",
            wf2.status_code == 201 and wf2j.get("param_defaults", {}).get("文件") == "销售表.xlsx"
            and set(wf2j.get("params", [])) == {"文件", "区域字段"},
            wf2.text[:240],
        )
        r = client.post(f"/api/workflows/{wf2j['id']}/run", json={"params": {"文件": "其他.xlsx"}})
        run2 = r.json().get("run", {}) if r.status_code == 200 else {}
        prompts2 = run2.get("prompts") or ["", ""]
        p0, p1 = prompts2[0], prompts2[-1]
        check(
            "运行工作流：参数替换 + 默认值兜底 + 注入步骤上下文",
            r.status_code == 200 and "其他.xlsx" in p0 and "第 1/2 步" in p0 and "本步任务" in p0
            and "整体目标" in p0 and "区域" in p1 and "fs_read" in p0,
            str(prompts2)[:320],
        )
        check(
            "多步工作流带衔接与收尾要求",
            "供下一步" in p0 and "最后一步" in p1 and "文件路径" in p1,
            str(prompts2)[:320],
        )

        wf3 = client.post("/api/workflows", json={
            "name": "缺参工作流", "params": [], "steps": ["读取 {文件}", "汇总结果"], "tools": [], "graph": {},
        }).json()
        r = client.post(f"/api/workflows/{wf3['id']}/run", json={"params": {}})
        check("缺少必填参数时拒绝运行", r.status_code == 400 and "文件" in r.text, f"{r.status_code} {r.text[:160]}")

        s_empty = client.post("/api/sessions", json={"title": "空对话"}).json()
        r = client.post("/api/workflows/draft", json={"session_id": s_empty["id"]})
        check("空对话不能生成工作流草稿", r.status_code == 400, f"{r.status_code} {r.text[:160]}")

        # ---------------- 技能库：代码技能注册为工具、试运行、危险代码拦截 ----------------
        code_skill = "def run(args: dict):\n    n = int(args.get('n') or 3)\n    return {'sum': sum(range(n + 1))}\n"
        r = client.post("/api/skills", json={
            "name": "求和", "slug": "sum_check", "kind": "code", "description": "算 1..n 的和",
            "code": code_skill, "params": [{"name": "n", "desc": "上限", "default": "5"}],
        })
        sk_id = r.json().get("id") if r.status_code == 201 else ""
        check("新建代码技能", r.status_code == 201 and r.json().get("tool") == "skill_sum_check", r.text[:200])
        tools_after = client.get("/api/tools").json()
        check("代码技能出现在工具列表", any(t["name"] == "skill_sum_check" for t in tools_after), str([t["name"] for t in tools_after][-6:]))
        r = client.post(f"/api/skills/{sk_id}/run", json={"args": {"n": "4"}})
        check("代码技能试运行", r.status_code == 200 and r.json().get("ok") and r.json()["result"]["sum"] == 10, r.text[:200])
        r = client.post("/api/tools/skill_sum_check/run", json={"args": {"n": "3"}})
        check("技能工具可经 /tools 试跑", r.status_code == 200 and r.json().get("ok") is True, r.text[:200])
        r = client.post("/api/skills", json={
            "name": "危险技能", "kind": "code", "code": "import os\ndef run(args):\n    os.system('echo hi')\n",
        })
        check("代码技能拒绝危险写法", r.status_code == 400 and "禁止" in r.text, r.text[:160])
        r = client.post("/api/skills", json={"name": "提示词技能", "kind": "prompt", "prompt": "按 {区域} 汇总销售额并说明最高区域"})
        check("新建提示词技能", r.status_code == 201 and r.json().get("kind") == "prompt", r.text[:200])
        r = client.post("/api/tools/load_skill/run", json={"args": {"skill": "提示词技能"}})
        ls = r.json() if r.status_code == 200 else {}
        check(
            "技能按需加载返回提示词做法",
            ls.get("ok") is True and "按 {区域} 汇总销售额" in (ls.get("output") or ""),
            str(ls)[:200],
        )
        r = client.post("/api/tools/load_skill/run", json={"args": {"skill": "求和"}})
        ls = r.json() if r.status_code == 200 else {}
        check(
            "技能加载识别代码技能工具名",
            ls.get("ok") is True and "skill_sum_check" in (ls.get("output") or ""),
            str(ls)[:200],
        )

        # ---------------- 工作流构建循环（明确任务 → 思考 → 调工具 → 校验 → 修正） ----------------
        build_events: list = []
        with client.stream("POST", "/api/workflows/build", json={"session_id": sid}, timeout=120) as res:
            if res.status_code == 200:
                for ev, payload in parse_sse(res.iter_lines()):
                    build_events.append((ev, payload))
        kinds_b = [e for e, _ in build_events]
        done_b = next((p for e, p in build_events if e == "done"), {})
        checks_b = [p for e, p in build_events if e == "check"]
        draft_b = done_b.get("draft") or {}
        new_skills_b = done_b.get("new_skills") or []
        check("构建循环返回流式事件", "thought" in kinds_b and "tool_call" in kinds_b and "done" in kinds_b, str(kinds_b)[:200])
        called_b = [p.get("name") for e, p in build_events if e == "tool_call"]
        check("构建循环搜索对话并新建技能", "search_messages" in called_b and len(new_skills_b) == 2
              and {x.get("slug") for x in new_skills_b} >= {"region_summary", "ratio_calc"},
              f"{called_b} {[x.get('slug') for x in new_skills_b]}")
        check(
            "校验先失败再经修正通过",
            any(c.get("ok") is False for c in checks_b) and any(c.get("ok") is True for c in checks_b)
            and done_b.get("rounds", 0) >= 1 and done_b.get("source") == "model",
            str(checks_b)[:240],
        )
        check(
            "构建产出草稿含参数默认值与技能引用",
            draft_b.get("name") and len(draft_b.get("steps") or []) == 3
            and (draft_b["steps"][1].get("skill") == "region_summary")
            and any("{文件=sales.xlsx}" in (s.get("text") or "") for s in draft_b.get("steps") or []),
            str(draft_b)[:260],
        )
        wf_b = client.post("/api/workflows", json={
            "name": draft_b.get("name"), "description": draft_b.get("description"),
            "params": [p["name"] for p in draft_b.get("params", [])],
            "steps": [s["text"] for s in draft_b.get("steps", [])],
            "tools": draft_b.get("tools", []),
            "steps_meta": draft_b.get("steps", []),
            "skills": [s.get("skill") for s in draft_b.get("steps", []) if s.get("skill")],
            "new_skills": new_skills_b,
        })
        wfb = wf_b.json() if wf_b.status_code == 201 else {}
        saved_skills = wfb.get("saved_skills") or []
        check(
            "保存工作流时一并入库新技能",
            wf_b.status_code == 201 and len(saved_skills) == 2
            and any(x["slug"] == "ratio_calc" and x["tool"] == "skill_ratio_calc" for x in saved_skills),
            wf_b.text[:240],
        )
        check(
            "工作流记录步骤技能与参数默认值",
            len(wfb.get("steps_meta") or []) == 3 and wfb.get("param_defaults", {}).get("文件") == "sales.xlsx"
            and "region_summary" in (wfb.get("skills") or []),
            str(wfb.get("skills"))[:200],
        )
        r = client.post(f"/api/workflows/{wfb['id']}/run", json={"params": {}})
        rb = r.json().get("run", {}) if r.status_code == 200 else {}
        prompts_b = rb.get("prompts") or []
        check(
            "运行工作流时展开提示词技能做法",
            r.status_code == 200 and len(prompts_b) == 3
            and "参考技能「按区域汇总分析」的做法" in prompts_b[1] and "分组汇总" in prompts_b[1],
            str(prompts_b)[:300],
        )
        # 构建器产出的代码技能此时已注册为工具，可被直接试跑
        r = client.post("/api/tools/skill_ratio_calc/run", json={"args": {"values": "10,20,30"}})
        env_b = json.loads((r.json().get("output") or "{}")) if r.status_code == 200 else {}
        check(
            "新建的代码技能可作为工具调用",
            r.status_code == 200 and r.json().get("ok") is True
            and (env_b.get("data") or {}).get("result", {}).get("ratios") == [16.7, 33.3, 50.0],
            r.text[:240],
        )

        # ---------------- 知识库（混合检索：BM25 + 向量 RRF 融合） ----------------
        r = client.post("/api/kb/documents/upload", files={"file": ("年假制度.txt", "年假政策：工作满一年可享受 5 天年假。".encode("utf-8"), "text/plain")})
        check("上传知识库文档", r.status_code == 201 and r.json()["chunk_count"] >= 1, r.text[:200])
        doc_id = r.json()["id"]
        # 检索门控：无关任务不预检索；明确查文档才注入来源
        _, ev_resume = stream_chat(client, sid, "帮我把我搭建的流程写成一个项目经历并作成简历")
        check("无关任务不触发知识库来源", not any(e == "sources" for e, _ in ev_resume), str(ev_resume)[:240])
        _, ev_kb = stream_chat(client, sid, "知识库里年假政策是什么")
        check("明确查知识库时注入来源", any(e == "sources" for e, _ in ev_kb), str(ev_kb)[:240])
        r = client.post("/api/kb/search", json={"query": "年假", "top_k": 3})
        body = r.json() if r.status_code == 200 else {}
        check(
            "未配置向量模型时退化为关键词检索",
            r.status_code == 200 and body.get("count") >= 1 and (body.get("retrieval") or {}).get("mode") == "bm25",
            r.text[:200],
        )
        st = client.get("/api/kb/embeddings/status").json()
        check("向量状态：未配置且覆盖为 0", st.get("configured") is False and st.get("covered") == 0 and st.get("total") >= 1, str(st)[:160])
        emb_cfg = client.post("/api/model-configs", json={
            "name": "向量模型", "base_url": f"http://127.0.0.1:{mock_port}/v1", "api_key": "sk-embed-123456",
            "model": "mock-embed", "kind": "embedding", "is_default": False,
        })
        check("创建向量模型配置", emb_cfg.status_code == 201 and emb_cfg.json().get("kind") == "embedding", emb_cfg.text[:160])
        emb_id = emb_cfg.json()["id"]
        r = client.post("/api/kb/embeddings/rebuild")
        check("重建向量索引成功", r.status_code == 200 and r.json().get("embedded") == r.json().get("total") and r.json().get("total") >= 1, r.text[:200])
        st = client.get("/api/kb/embeddings/status").json()
        check("向量覆盖度补齐", st.get("configured") is True and st.get("covered") == st.get("total"), str(st)[:160])
        r = client.post("/api/kb/search", json={"query": "年假", "top_k": 3})
        body = r.json() if r.status_code == 200 else {}
        vec_meta = (body.get("retrieval") or {}).get("vector") or {}
        check(
            "混合检索模式生效",
            r.status_code == 200 and body.get("count") >= 1 and (body.get("retrieval") or {}).get("mode") == "hybrid" and vec_meta.get("available") is True,
            r.text[:260],
        )
        r = client.post("/api/tools/kb_search/run", json={"args": {"query": "年假"}})
        try:
            run_body = r.json()
            kb_env = json.loads(run_body.get("output") or "{}")
        except Exception:
            run_body, kb_env = {}, {}
        check(
            "kb_search 工具返回混合检索标注",
            r.status_code == 200 and run_body.get("ok") is True and "混合检索" in str(kb_env.get("summary", "")),
            f"{r.status_code} {str(run_body)[:200]}",
        )
        # embedding 端点失效 → 检索自动降级 BM25 并标注
        dead_port = free_port()
        client.put(f"/api/model-configs/{emb_id}", json={"base_url": f"http://127.0.0.1:{dead_port}/v1"})
        r = client.post("/api/kb/search", json={"query": "年假", "top_k": 3})
        body = r.json() if r.status_code == 200 else {}
        check(
            "embedding 失败自动降级 BM25",
            r.status_code == 200 and body.get("count") >= 1 and (body.get("retrieval") or {}).get("mode") == "bm25" and "不可用" in str((body.get("retrieval") or {}).get("note", "")),
            r.text[:260],
        )
        client.put(f"/api/model-configs/{emb_id}", json={"base_url": f"http://127.0.0.1:{mock_port}/v1"})
        client.delete(f"/api/model-configs/{emb_id}")
        doc = client.post("/api/kb/documents/from-workspace", json={"path": "../secret.txt"})
        check("知识库 from-workspace 拒绝越界", doc.status_code in (403, 404), str(doc.status_code))
        check("删除知识库文档", client.delete(f"/api/kb/documents/{doc_id}").status_code == 204)

        # ---------------- shell 配置 ----------------
        r = client.put("/api/shell-config", json={"enabled": False, "allowlist": ["../evil"]})
        check("shell 白名单拒绝非法命令名", r.status_code == 400, f"{r.status_code} {r.text[:120]}")
        r = client.put("/api/shell-config", json={"enabled": False, "allowlist": ["git", "python"]})
        check("shell 白名单保存", r.status_code == 200)

        # ---------------- 桌面工具（真实桌面会话；点击动作用审批拒绝验证，不会真的点击） ----------------
        tools_list = client.get("/api/tools").json()
        desktop_names = ("desktop_screenshot", "desktop_ui_tree", "desktop_input", "desktop_window")
        check(
            "桌面工具已注册",
            all(any(t["name"] == n for t in tools_list) for n in desktop_names),
            str([t["name"] for t in tools_list][-8:]),
        )
        check("桌面工具默认关闭", all(not t["enabled"] for t in tools_list if t["name"] in desktop_names))
        toggled_ok = all(
            client.patch(f"/api/tools/{n}", json={"enabled": True}).status_code == 200 for n in desktop_names
        )
        check("桌面工具开关打开", toggled_ok)
        r = client.post("/api/tools/desktop_screenshot/run", json={})
        try:
            body = r.json()
        except Exception:
            body = {}
        try:
            run_env = json.loads(body.get("output") or "{}")
        except Exception:
            run_env = {}
        check("截屏试跑无会话返回 no_session", r.status_code == 200 and body.get("ok") is False and run_env.get("code") == "no_session", f"{r.status_code} {str(body)[:160]}")

        def _env(p):
            try:
                return json.loads(p.get("output") or "{}")
            except Exception:
                return {}

        def on_desktop(ev, payload):
            if ev != "approval":
                return
            ap_id = payload.get("id")
            kind = payload.get("kind")
            if not ap_id:
                return
            decision = "approve" if kind in ("desktop_screenshot", "desktop_window") else "reject"
            with httpx.Client(base_url=base, timeout=30) as c2:
                c2.post(f"/api/approvals/{ap_id}", json={"decision": decision})

        code, events = stream_chat(client, sid, "桌面测试", on_event=on_desktop)
        dk = [e for e, _ in events]
        check("桌面对话流完成", code == 200 and "done" in dk, str(dk[-8:]))
        d_results = [p for e, p in events if e == "tool_result"]
        d_names = [p.get("name") for p in d_results]
        check("桌面四工具依次调用", all(n in d_names for n in desktop_names), str(d_names))
        tree_env = _env(next((p for p in d_results if p.get("name") == "desktop_ui_tree"), {}))
        check("窗口树读取成功（返回窗口清单或元素）", tree_env.get("ok") is True, str(tree_env)[:220])
        shot_env = _env(next((p for p in d_results if p.get("name") == "desktop_screenshot"), {}))
        check("截屏成功且无视觉模型时降级", shot_env.get("ok") is True and shot_env.get("data", {}).get("vision", {}).get("available") is False, str(shot_env)[:240])
        shot_dir = data_dir / "workspace" / ".agent" / "screenshots"
        check("截图文件落盘到工作区", any(shot_dir.glob("desktop-*.png")), str(shot_dir))
        inp_env = _env(next((p for p in d_results if p.get("name") == "desktop_input"), {}))
        check("桌面点击被审批拒绝", inp_env.get("ok") is False and inp_env.get("code") == "approval_denied", str(inp_env)[:220])
        win_env = _env(next((p for p in d_results if p.get("name") == "desktop_window"), {}))
        check("窗口列表成功", win_env.get("ok") is True and isinstance(win_env.get("data", {}).get("windows"), list), str(win_env)[:180])
        audit_d = client.get("/api/audit?tool=desktop_screenshot").json()
        check("桌面截屏写审计", any(a.get("tool") == "desktop_screenshot" for a in audit_d), str(audit_d)[:160])
        for n in desktop_names:
            client.patch(f"/api/tools/{n}", json={"enabled": False})

        # ---------------- 应用启动 app_launch（M1 最小闭环：启动 → 等窗口就绪 → 返回标题） ----------------
        tools_al = client.get("/api/tools").json()
        al_item = next((t for t in tools_al if t["name"] == "app_launch"), None)
        check(
            "app_launch 已注册且默认关闭",
            bool(al_item) and al_item.get("category") == "desktop" and al_item.get("enabled") is False,
            str(al_item)[:180],
        )
        r = client.patch("/api/tools/app_launch", json={"enabled": True})
        check("app_launch 开关打开", r.status_code == 200 and r.json().get("enabled") is True)
        r = client.post("/api/tools/app_launch/run", json={"args": {"target": "notepad"}})
        try:
            body_al = r.json()
        except Exception:
            body_al = {}
        try:
            run_al = json.loads(body_al.get("output") or "{}")
        except Exception:
            run_al = {}
        check(
            "app_launch 试跑无会话返回 no_session",
            r.status_code == 200 and body_al.get("ok") is False and run_al.get("code") == "no_session",
            f"{r.status_code} {str(body_al)[:160]}",
        )
        code, events = stream_chat(client, sid, "应用启动验收")
        al_envs = [_env(p) for e, p in events if e == "tool_result" and p.get("name") == "app_launch"]
        launch_env = al_envs[0] if len(al_envs) > 0 else {}
        missing_env = al_envs[1] if len(al_envs) > 1 else {}
        badurl_env = al_envs[2] if len(al_envs) > 2 else {}
        cmd_env = al_envs[3] if len(al_envs) > 3 else {}
        al_aps_low = [p for e, p in events if e == "approval" and p.get("kind") == "app_launch"]
        launch_title = str(launch_env.get("data", {}).get("window_title", ""))
        check(
            "app_launch 启动记事本并等到窗口",
            launch_env.get("ok") is True
            and launch_env.get("data", {}).get("window_found") is True
            and ("记事本" in launch_title or "notepad" in launch_title.lower()),
            str(launch_env)[:260],
        )
        check(
            "app_launch 白名单别名启动不弹审批（low 自动放行）",
            len(al_envs) == 4 and al_aps_low == [],
            f"n={len(al_envs)} approvals={[p.get('kind') for e, p in events if e == 'approval']}",
        )
        check(
            "app_launch 不存在的应用返回 app_not_found",
            missing_env.get("ok") is False and missing_env.get("code") == "app_not_found",
            str(missing_env)[:220],
        )
        check(
            "app_launch 非浏览器带 url 返回 invalid_args",
            badurl_env.get("ok") is False and badurl_env.get("code") == "invalid_args",
            str(badurl_env)[:200],
        )
        check(
            "app_launch 命令行宿主 cmd 被拒且不弹卡",
            cmd_env.get("ok") is False
            and cmd_env.get("code") == "invalid_args"
            and "shell_exec" in str(cmd_env.get("summary", ""))
            and al_aps_low == [],
            str(cmd_env)[:260],
        )
        audit_al = client.get("/api/audit?tool=app_launch").json()
        check("app_launch 写审计", any(a.get("tool") == "app_launch" for a in audit_al), str(audit_al)[:160])
        # 关闭测试窗口/进程，避免残留
        for pid in (launch_env.get("data", {}).get("window_pid"), launch_env.get("data", {}).get("pid")):
            if pid:
                try:
                    subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=15)
                except Exception:
                    pass
        time.sleep(0.6)
        pids_before = win_pids("notepad.exe")

        # 绝对路径启动 → risk=high 弹审批卡 → 测试里拒绝 → approval_denied 且不产生新进程
        hi_aps: list[dict] = []

        def on_al(ev, payload):
            if ev != "approval":
                return
            hi_aps.append(payload)
            ap_id = payload.get("id")
            if ap_id:
                with httpx.Client(base_url=base, timeout=30) as c2:
                    c2.post(f"/api/approvals/{ap_id}", json={"decision": "reject"})

        code_hi, events_hi = stream_chat(client, sid, "应用启动审批验收", on_event=on_al)
        hi_envs = [_env(p) for e, p in events_hi if e == "tool_result" and p.get("name") == "app_launch"]
        hi_env = hi_envs[0] if hi_envs else {}
        al_aps_hi = [p for p in hi_aps if p.get("kind") == "app_launch"]
        hi_payload = (al_aps_hi[0].get("payload") or {}) if al_aps_hi else {}
        check(
            "app_launch 绝对路径启动弹审批（risk=high）",
            code_hi == 200
            and len(al_aps_hi) == 1
            and hi_payload.get("risk") == "high"
            and "notepad.exe" in str(hi_payload.get("how", "")).lower(),
            str(al_aps_hi)[:320],
        )
        check(
            "app_launch 绝对路径启动被拒返回 approval_denied",
            hi_env.get("ok") is False and hi_env.get("code") == "approval_denied",
            str(hi_env)[:240],
        )
        pids_after = win_pids("notepad.exe")
        check(
            "app_launch 被拒绝后没有新记事本进程",
            code_hi == 200 and all(p in pids_before for p in pids_after) and len(pids_after) <= len(pids_before),
            f"before={sorted(pids_before)} after={sorted(pids_after)}",
        )
        client.patch("/api/tools/app_launch", json={"enabled": False})

        # ---------------- 任务规划器 M2 离线锚点（只测导入与解析，不调 LLM） ----------------
        _tp_ok = False
        _tp_detail = ""
        sys.path.insert(0, str(BACKEND))
        try:
            from app.core.task_planner import fallback_plan as _fb_plan
            from app.core.task_planner import parse_plan as _parse_plan

            _p = _parse_plan(
                '{"steps":[{"text":"打开记事本","tool":"app_launch","verify":{"kind":"window_title_contains","value":"记事本"}}]}',
                ["app_launch"],
            )
            _fb = _fb_plan("打开记事本")
            _tp_ok = (
                len(_p.steps) == 1
                and _p.steps[0].text == "打开记事本"
                and _p.steps[0].tool == "app_launch"
                and _p.steps[0].verify.kind == "window_title_contains"
                and _p.steps[0].verify.value == "记事本"
                and _p.source == "llm"
                and _fb.source == "fallback"
                and len(_fb.steps) == 1
            )
            _tp_detail = _p.model_dump_json()[:200]
        except Exception as exc:  # noqa: BLE001
            _tp_detail = f"{type(exc).__name__}: {exc}"
        finally:
            try:
                sys.path.remove(str(BACKEND))
            except ValueError:
                pass
        check("任务规划器可离线导入与解析（M2 锚点）", _tp_ok, _tp_detail)

        # ---------------- 分层感知路由 M4 离线锚点（不碰真实桌面、不调 VLM） ----------------
        _pr_ok = False
        _pr_detail = ""
        sys.path.insert(0, str(BACKEND))
        try:
            import asyncio as _asyncio

            from app.core.perception_router import clear_log as _pr_clear
            from app.core.perception_router import get_log as _pr_get_log
            from app.core.perception_router import perceive as _pr_perceive
            from app.core.perception_router import plan_channels as _pr_plan

            _chain, _why = _pr_plan("看看浏览器页面有没有进 GitHub")
            _vlm_calls = {"n": 0}

            def _fake_vlm(q, p):
                _vlm_calls["n"] += 1
                return True, "假 VLM 描述", {"description": "假 VLM 描述"}

            _dec = _asyncio.run(
                _pr_perceive(
                    "确认记事本是否打开",
                    window="记事本",
                    sources={
                        "titles": lambda: [{"title": "无标题 - 记事本", "process": "notepad.exe", "visible": True}],
                        "ui_nodes": lambda w: {"window": "无标题 - 记事本", "nodes": [{"name": "文本编辑器", "value": ""}]},
                        "current_url": lambda w: "",
                        "vlm": _fake_vlm,
                    },
                )
            )
            _logs_ok = len(_pr_get_log(5)) >= 1
            _pr_clear()
            _pr_ok = (
                bool(_chain)
                and _chain[0] == "browser"
                and _dec.channel == "os"
                and _dec.channel != "none"
                and _vlm_calls["n"] == 0
                and _dec.vlm_called is False
                and _logs_ok
            )
            _pr_detail = (
                f"chain={_chain} channel={_dec.channel} tried={[(s.channel, s.ok) for s in _dec.tried]} "
                f"vlm_calls={_vlm_calls['n']}"
            )
        except Exception as _exc:  # noqa: BLE001
            _pr_detail = f"{type(_exc).__name__}: {_exc}"
        finally:
            try:
                sys.path.remove(str(BACKEND))
            except ValueError:
                pass
        check("分层感知路由可离线导入与感知（M4 锚点）", _pr_ok, _pr_detail)

        # ---------------- 闭环编排 M6 离线锚点（全部注入假依赖，不联网、不碰桌面） ----------------
        _rt_ok = False
        _rt_detail = ""
        sys.path.insert(0, str(BACKEND))
        try:
            import asyncio as _asyncio_rt

            from app.core.desktop_task_runner import RunReport as _RunReport
            from app.core.desktop_task_runner import run_task as _run_task
            from app.core.task_planner import PlannedStep as _PStep
            from app.core.task_planner import StepVerify as _SVerify

            class _FakePlan:
                steps = [
                    _PStep(
                        text="打开记事本",
                        tool="app_launch",
                        args={"target": "notepad"},
                        verify=_SVerify(kind="window_title_contains", value="Notepad"),
                    )
                ]
                source = "llm"
                goal = "打开记事本"
                warnings = []
                revision = None

            async def _fake_plan(goal, available_tools, *, target=None, max_steps=10):
                return _FakePlan()

            async def _fake_perceive(question, *, step_text=""):
                return {"channel": "os", "degraded": False, "vlm_called": False, "elapsed_ms": 3}

            async def _fake_verify(kind, value):
                return {"verified": True, "reason": "窗口命中 Notepad"}

            async def _fake_runner(tool, args):
                return json.dumps({"ok": True, "summary": "已启动记事本", "data": {}, "code": "", "error": "", "truncated": False}, ensure_ascii=False)

            _rep = _asyncio_rt.run(
                _run_task(
                    "打开记事本",
                    available_tools=["app_launch", "task_verify"],
                    plan_fn=_fake_plan,
                    perceive_fn=_fake_perceive,
                    verify_fn=_fake_verify,
                    tool_runner=_fake_runner,
                )
            )
            _rt_ok = (
                isinstance(_rep, _RunReport)
                and _rep.success is True
                and len(_rep.steps_trace) == 1
                and _rep.steps_trace[0].action_ok is True
                and _rep.steps_trace[0].verified is True
                and _rep.steps_executed == 1
            )
            _rt_detail = f"success={_rep.success} steps={len(_rep.steps_trace)} reason={_rep.final_reason}"
        except Exception as _exc:  # noqa: BLE001
            _rt_detail = f"{type(_exc).__name__}: {_exc}"
        finally:
            try:
                sys.path.remove(str(BACKEND))
            except ValueError:
                pass
        check("闭环编排可离线导入并跑通 1 步（M6 锚点）", _rt_ok, _rt_detail)

        # ---------------- 执行验证器 task_verify（M3：真机验证窗口标题 / UIA 元素 + 审计） ----------------
        tools_tv = client.get("/api/tools").json()
        tv_item = next((t for t in tools_tv if t["name"] == "task_verify"), None)
        check(
            "task_verify 已注册且只读默认开启",
            bool(tv_item)
            and tv_item.get("category") == "desktop"
            and tv_item.get("danger") is False
            and tv_item.get("default_enabled") is True
            and tv_item.get("enabled") is True,
            str(tv_item)[:240],
        )
        for n in ("app_launch", "desktop_ui_tree"):
            client.patch(f"/api/tools/{n}", json={"enabled": True})

        # 一轮内：app_launch 启动记事本 → desktop_ui_tree 读真实元素树 → 用实测标题关键词/元素名调 task_verify
        code_v, events_v = stream_chat(client, sid, "执行验证验收")
        v_results = [(_env(p), p) for e, p in events_v if e == "tool_result"]
        launch_env2 = next((env for env, p in v_results if p.get("name") == "app_launch"), {})
        tree_env2 = next((env for env, p in v_results if p.get("name") == "desktop_ui_tree"), {})
        tree_elems = (tree_env2.get("data") or {}).get("elements") or []
        elem_name = next((str(el.get("name", "")).strip() for el in tree_elems if str(el.get("name", "")).strip()), "")
        win_title = str(
            (tree_env2.get("data") or {}).get("window")
            or (launch_env2.get("data") or {}).get("window_title")
            or ""
        )
        tv_envs = [env for env, p in v_results if p.get("name") == "task_verify"]
        tv_hit = tv_envs[0] if len(tv_envs) > 0 else {}
        tv_miss = tv_envs[1] if len(tv_envs) > 1 else {}
        tv_ui = tv_envs[2] if len(tv_envs) > 2 else {}
        check(
            "task_verify 窗口标题命中（用实测标题关键词）",
            tv_hit.get("ok") is True
            and (tv_hit.get("data") or {}).get("verified") is True
            and (tv_hit.get("data") or {}).get("channel") == "os"
            and isinstance((tv_hit.get("data") or {}).get("observed"), dict),
            f"{str(tv_hit)[:260]} title={win_title!r}",
        )
        check(
            "task_verify 窗口标题不命中返回 verify_failed",
            tv_miss.get("ok") is False
            and tv_miss.get("code") == "verify_failed"
            and (tv_miss.get("data") or {}).get("verified") is False,
            str(tv_miss)[:260],
        )
        check(
            "task_verify ui_contains 用实测元素名验证通过",
            tv_ui.get("ok") is True
            and (tv_ui.get("data") or {}).get("verified") is True
            and (tv_ui.get("data") or {}).get("channel") == "uia"
            and str(((tv_ui.get("data") or {}).get("observed") or {}).get("matched", "")).strip() == elem_name
            and bool(elem_name),
            f"{str(tv_ui)[:300]} elem={elem_name!r}",
        )
        audit_tv = client.get("/api/audit?tool=task_verify").json()
        check(
            "task_verify 写审计",
            isinstance(audit_tv, list) and any(a.get("tool") == "task_verify" for a in audit_tv),
            str(audit_tv)[:160],
        )
        # 清理记事本进程、恢复工具开关
        for pid in ((launch_env2.get("data") or {}).get("window_pid"), (launch_env2.get("data") or {}).get("pid")):
            if pid:
                try:
                    subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=15)
                except Exception:
                    pass
        time.sleep(0.5)
        for n in ("app_launch", "desktop_ui_tree"):
            client.patch(f"/api/tools/{n}", json={"enabled": False})

        # ---------------- MCP（stdio server：注册 → 连接发现 → 审批闸门 → 信任后试跑 → 停用删除） ----------------
        r = client.post(
            "/api/mcp/servers",
            json={"name": "demo", "command": str(PY), "args": str(ROOT / "tests" / "fake_mcp_server.py"), "env": "PYTHONIOENCODING=utf-8"},
        )
        check("MCP server 创建", r.status_code == 200 and r.json().get("slug") == "demo", r.text[:200])
        mcp_id = r.json()["id"]
        r = client.post("/api/mcp/servers", json={"name": "Demo", "command": "x"})
        check("MCP 重名 slug 拒绝", r.status_code == 400, f"{r.status_code} {r.text[:120]}")
        r = client.post(f"/api/mcp/servers/{mcp_id}/test")
        test_body = r.json() if r.status_code == 200 else {}
        check(
            "MCP 连接发现工具",
            r.status_code == 200 and test_body.get("ok") and [t["name"] for t in test_body.get("tools", [])] == ["echo", "add"],
            f"{r.status_code} {r.text[:220]}",
        )
        mcp_names = ("mcp_demo_echo", "mcp_demo_add")
        tools_list = client.get("/api/tools").json()
        check(
            "MCP 工具已注册到工具页",
            all(any(t["name"] == n for t in tools_list) for n in mcp_names),
            str([t["name"] for t in tools_list if t["name"].startswith("mcp_")]),
        )
        check(
            "MCP 未信任标记每次确认",
            all(t["confirm"] and t["category"] == "mcp" for t in tools_list if t["name"] in mcp_names),
        )
        r = client.post("/api/tools/mcp_demo_echo/run", json={"args": {"text": "hi"}})
        try:
            body = r.json()
            run_env = json.loads(body.get("output") or "{}")
        except Exception:
            body, run_env = {}, {}
        check(
            "MCP 未信任试跑要求批准",
            r.status_code == 200 and body.get("ok") is False and run_env.get("code") == "approval_required",
            f"{r.status_code} {str(body)[:160]}",
        )
        r = client.patch(f"/api/mcp/servers/{mcp_id}", json={"trusted": True})
        check("MCP 标记信任", r.status_code == 200 and r.json().get("trusted") is True, r.text[:160])
        r = client.post("/api/tools/mcp_demo_echo/run", json={"args": {"text": "你好"}})
        try:
            body = r.json()
            echo_env = json.loads(body.get("output") or "{}")
        except Exception:
            body, echo_env = {}, {}
        check(
            "MCP echo 信任后试跑成功",
            r.status_code == 200 and body.get("ok") is True and "echo: 你好" in str(echo_env.get("data", {}).get("content", "")),
            f"{r.status_code} {str(body)[:200]}",
        )
        r = client.post("/api/tools/mcp_demo_add/run", json={"args": {"a": 2, "b": 3}})
        try:
            body = r.json()
            add_env = json.loads(body.get("output") or "{}")
        except Exception:
            body, add_env = {}, {}
        check(
            "MCP add 试跑结果正确",
            r.status_code == 200 and body.get("ok") is True and add_env.get("data", {}).get("content", "").strip() == "5",
            f"{r.status_code} {str(body)[:200]}",
        )
        r = client.patch(f"/api/mcp/servers/{mcp_id}", json={"enabled": False})
        check("MCP 停用", r.status_code == 200 and r.json().get("enabled") is False and r.json().get("status") == "stopped", r.text[:160])
        tools_list = client.get("/api/tools").json()
        check("MCP 停用后工具下线", all(t["name"] not in mcp_names for t in tools_list))
        client.patch(f"/api/mcp/servers/{mcp_id}", json={"enabled": True, "trusted": True})
        tools_list = client.get("/api/tools").json()
        check("MCP 重新启用后工具回归", all(any(t["name"] == n for t in tools_list) for n in mcp_names))
        r = client.delete(f"/api/mcp/servers/{mcp_id}")
        check("MCP 删除", r.status_code == 200 and client.get("/api/mcp/servers").json() == [], f"{r.status_code}")
        tools_list = client.get("/api/tools").json()
        check("MCP 删除后工具下线", all(t["name"] not in mcp_names for t in tools_list))

        # ---------------- 新手引导 / 场景一键配置 / 侧边助手 ----------------
        r = client.get("/api/setup/status")
        check("引导状态接口", r.status_code == 200 and r.json()["onboarding_done"], r.text[:200])
        check("场景列表 4 项", len(client.get("/api/setup/scenarios").json()) == 4)
        check("MCP 模板列表", len(client.get("/api/setup/mcp-templates").json()) >= 5)
        check("模型预设含对话/向量/视觉", all(k in client.get("/api/setup/model-presets").json() for k in ("chat", "embedding", "vision")))

        r = client.post("/api/setup/shell", json={"enabled": True, "allowlist": ["git", "python", "npm", "node"]})
        check("命令执行双开关合并", r.status_code == 200 and r.json()["shell"]["enabled"] and r.json()["tool_enabled"])
        tools_now = client.get("/api/tools").json()
        check("shell_exec 工具已同步开启", any(t["name"] == "shell_exec" and t["enabled"] for t in tools_now))
        r = client.post("/api/setup/scenarios/dev", json={})
        check("场景 dev 一键配置", r.status_code == 200 and r.json()["ok"] and any("命令执行" in a for a in r.json()["actions"]), r.text[:300])

        r = client.get("/api/assistant/session")
        check("助手会话建立并返回状态", r.status_code == 200 and r.json()["status"]["onboarding_done"], r.text[:200])
        asid = r.json()["id"]
        check("助手会话不污染普通会话列表", all(s["id"] != asid for s in client.get("/api/sessions").json()))

        with client.stream("POST", "/api/assistant/chat", json={"content": "助手配置验收"}, timeout=90) as res:
            a_events = [(ev, payload) for ev, payload in parse_sse(res.iter_lines())]
        check("助手流式事件完成", any(ev == "done" for ev, _ in a_events), str([e for e, _ in a_events])[:200])
        check("助手只调用 setup_* 工具", all(
            (d.get("name") or "").startswith("setup_")
            for ev, d in a_events if ev == "tool_call"
        ), str([d for ev, d in a_events if ev == "tool_call"])[:200])
        check("助手调用 setup_status", any(ev == "tool_call" and d.get("name") == "setup_status" for ev, d in a_events))
        check("助手状态接口", client.get("/api/assistant/status").status_code == 200)

        def assistant_stream(content):
            collected = []

            def on_approval(ev, payload):
                ap_id = payload.get("id")
                if ap_id:
                    with httpx.Client(base_url=base, timeout=30) as c3:
                        c3.post(f"/api/approvals/{ap_id}", json={"decision": "approve"})

            with client.stream("POST", "/api/assistant/chat", json={"content": content}, timeout=120) as res:
                for ev, payload in parse_sse(res.iter_lines()):
                    if ev == "approval":
                        on_approval(ev, payload)
                    collected.append((ev, payload))
            return collected

        # 应用助手：带路定位界面
        nav_events = assistant_stream("助手带路验收")
        nav_out = [str(p.get("output", "")) for ev, p in nav_events if ev == "tool_result"]
        check("助手定位切换模型界面返回 ui", any('"route": "/settings"' in o and '"anchor": "models"' in o for o in nav_out), str(nav_out)[:300])

        # 应用助手：切换默认模型
        mc = client.post("/api/model-configs", json={
            "name": "C", "base_url": f"http://127.0.0.1:{mock_port}/v1", "api_key": "sk-c-123456",
            "model": "mock-model-2", "is_default": False,
        })
        check("创建待切换模型 C", mc.status_code == 201, mc.text[:160])
        sw_events = assistant_stream("助手切换模型验收")
        sw_out = [str(p.get("output", "")) for ev, p in sw_events if ev == "tool_result"]
        check("助手切换默认模型成功", any('"refresh": "models"' in o for o in sw_out), str(sw_out)[:300])
        check("默认模型已变为 C", any(c["name"] == "C" and c["is_default"] for c in client.get("/api/model-configs").json()))

        # 应用助手：盘点 + 搭建技能 + 搭建工作流 + 知识库状态
        build_events = assistant_stream("助手搭建验收")
        build_out = [str(p.get("output", "")) for ev, p in build_events if ev == "tool_result"]
        check("助手盘点模型列表", any("mock-model-2" in o for o in build_out), str(build_out)[:200])
        check("助手搭建技能成功", any("助手建的技能" in o for o in build_out), str(build_out)[:300])
        check("助手搭建工作流成功", any("助手建的工作流" in o for o in build_out), str(build_out)[:300])
        check("助手新建技能出现在技能库", any(s["name"] == "助手建的技能" for s in client.get("/api/skills").json()))
        check("助手新建工作流出现在列表", any(w["name"] == "助手建的工作流" for w in client.get("/api/workflows").json()))

        r = client.post("/api/setup/scenarios/mcp", json={"options": {"template": "filesystem", "dir": str(tmp)}})
        check("场景 mcp 模板参数校验", r.status_code == 200 and isinstance(r.json()["actions"], list), r.text[:200])

        # ---------------- 删除会话清理 ----------------
        r = client.post("/api/sessions", json={"title": "待删除"})
        dsid = r.json()["id"]
        stream_chat(client, dsid, "你好")
        client.put(f"/api/sessions/{dsid}/budget", json={"limit": 5000})
        check("删除会话", client.delete(f"/api/sessions/{dsid}").status_code == 204)
        check("删除后消息不可访问", client.get(f"/api/sessions/{dsid}/messages").status_code == 404)
        check("删除后上下文不可访问", client.get(f"/api/sessions/{dsid}/context").status_code == 404)

        # ---------------- 风险守卫：危险操作 / 越权拦截 / PII 外发确认 ----------------
        def _env(p):
            try:
                return json.loads(p.get("output") or "{}")
            except Exception:  # noqa: BLE001
                return {}

        code, events = stream_chat(client, sid, "风险守卫验收")
        r_env = [_env(p) for e, p in events if e == "tool_result"]
        pii_r = next((x for x in r_env if isinstance(x.get("data"), dict) and "findings" in x["data"]), {})
        check("风险守卫：pii_scan 命中并脱敏",
              pii_r.get("ok") and pii_r["data"].get("count") == 2
              and "138****5678" in str(pii_r["data"].get("findings", ""))
              and "13812345678" not in str(pii_r),
              str(pii_r)[:300])
        check("风险守卫：risk_assess 标记危险命令",
              any(isinstance(x.get("data"), dict) and isinstance(x["data"].get("risk"), dict)
                  and x["data"].get("blocked") and "危险命令" in str(x.get("summary", ""))
                  for x in r_env), str(r_env)[:300])
        check("风险守卫：内网地址被系统级拦截",
              any(x.get("code") == "risk_blocked" for x in r_env), str(r_env)[:300])
        check("风险守卫：普通 Python 计算免审批",
              any("risk_ok" in str((x.get("data") or {}).get("stdout", "")) for x in r_env), str(r_env)[:300])
        check("风险守卫：拦截事件进入步骤条",
              any(s.get("phase") == "risk" for s in [p for e, p in events if e == "step"]))

        declined = {"n": 0}

        def decline_risk(ev, payload):
            if ev != "approval":
                return
            ap_id = payload.get("id")
            if not ap_id:
                return
            kind = payload.get("kind")
            decision = "reject" if kind == "risk" else "approve"
            if kind == "risk":
                declined["n"] += 1
            with httpx.Client(base_url=base, timeout=30) as c2:
                c2.post(f"/api/approvals/{ap_id}", json={"decision": decision})

        code, events = stream_chat(client, sid, "外发 PII 验收", on_event=decline_risk)
        aps = [p for e, p in events if e == "approval"]
        out_env = [_env(p) for e, p in events if e == "tool_result"]
        risk_aps = [p for p in aps if p.get("kind") == "risk"]
        check("风险守卫：外发 PII 弹出风险确认卡片",
              declined["n"] == 1 and any("个人信息" in str(p.get("summary", "")) for p in risk_aps),
              str(risk_aps)[:300])
        check("风险守卫：拒绝后未执行外发",
              any(x.get("code") == "risk_declined" for x in out_env), str(out_env)[:300])

        # ---------------- 输入框「+」：主动选择技能/工具/快捷控制 + 截屏图片附件 ----------------
        r = client.post("/api/sessions", json={"title": "主动选择测试"})
        psid = r.json()["id"]
        sk = client.post("/api/skills", json={
            "name": "冒烟选择技能", "kind": "prompt",
            "prompt": "先列出三个要点，再给出结论。",
        })
        pick_slug = sk.json().get("slug") if sk.status_code == 201 else ""
        check("主动选择：准备待选技能", bool(pick_slug), sk.text[:160])
        code, events = stream_chat(
            client, psid, "主动选择验收",
            extra={"skills": [pick_slug], "tools": ["calculator"], "quick": ["kb", "saver"]},
        )
        check("主动选择：对话正常完成", code == 200 and any(e == "done" for e, _ in events), str(events)[-200:])
        last_req = json.loads(mock_log.read_text(encoding="utf-8").strip().splitlines()[-1])
        sys_text = " ".join(str(m.get("content", "")) for m in last_req["messages"] if m.get("role") == "system")
        check("主动选择：注入指定技能做法与选择块",
              "【用户主动选择】" in sys_text and "按用户指定技能执行：冒烟选择技能" in sys_text
              and "先列出三个要点" in sys_text and "先查本地知识库" in sys_text,
              sys_text[:300])
        check("主动选择：指定/快捷工具本轮可用",
              "calculator" in last_req["tools"] and "kb_search" in last_req["tools"],
              str(last_req.get("tools"))[:200])
        rows = client.get(f"/api/sessions/{psid}/messages").json()
        u = next((m for m in rows if m["role"] == "user"), {})
        picks = u.get("picks") or {}
        check("主动选择：写入消息记录",
              any(s.get("name") == "冒烟选择技能" for s in picks.get("skills", []))
              and any(t.get("name") == "calculator" for t in picks.get("tools", []))
              and {q.get("id") for q in picks.get("quick", [])} == {"kb", "saver"},
              str(picks)[:200])

        png_bytes = bytes.fromhex(
            "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
            "1f15c4890000000d49444154789c6360000002000100e221bc330000000049454e44ae426082"
        )
        up = client.post(
            "/api/workspace/upload",
            files={"file": ("shot_test.png", png_bytes, "image/png")},
            data={"path": "uploads/shot_test.png"},
        )
        check("截屏：上传图片附件", up.status_code == 201, up.text[:160])
        code, events = stream_chat(
            client, psid, "看看这张图",
            attachments=[{"path": "uploads/shot_test.png", "name": "shot_test.png"}],
        )
        check("截屏：图片附件对话正常完成", code == 200 and any(e == "done" for e, _ in events), str(events)[-200:])
        last_req = json.loads(mock_log.read_text(encoding="utf-8").strip().splitlines()[-1])
        sys_text = " ".join(str(m.get("content", "")) for m in last_req["messages"] if m.get("role") == "system")
        check("截屏：无视觉模型时给出说明而不报错",
              "图片附件的画面内容" in sys_text and ("尚未配置视觉模型" in sys_text or "未能识别画面内容" in sys_text),
              sys_text[-260:])

        # ---------------- 结论 ----------------
        failed = [r for r in RESULTS if not r[1]]
        print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} 项通过")
        return 1 if failed else 0
    finally:
        client.close()
        for proc in (server, mock):
            try:
                proc.terminate()
                proc.wait(timeout=5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
