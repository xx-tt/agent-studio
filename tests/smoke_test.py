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


def stream_chat(client: httpx.Client, session_id: str, content: str, on_event=None):
    events = []
    with client.stream("POST", f"/api/sessions/{session_id}/chat", json={"content": content}, timeout=90) as res:
        if res.status_code != 200:
            return res.status_code, events
        for ev, payload in parse_sse(res.iter_lines()):
            events.append((ev, payload))
            if on_event:
                on_event(ev, payload)
    return 200, events


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="agent_smoke_"))
    data_dir = tmp / "data"
    env = dict(os.environ)
    env["AGENT_DATA_DIR"] = str(data_dir)
    env.pop("AGENT_LAUNCH_TOKEN", None)

    mock_port = free_port()
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    mock = subprocess.Popen([str(PY), str(MOCK), str(mock_port)], cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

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
        msgs = client.get(f"/api/sessions/{sid}/messages").json()
        check("消息落库（user + assistant）", len(msgs) >= 2 and msgs[-1]["role"] == "assistant" and "收到" in msgs[-1]["content"])
        page = client.get(f"/api/sessions/{sid}/messages?limit=1").json()
        check("消息分页 limit", len(page) == 1 and page[0]["id"] == msgs[-1]["id"])
        older = client.get(f"/api/sessions/{sid}/messages?limit=50&before={msgs[-1]['id']}").json()
        check("消息分页 before", all(m["id"] < msgs[-1]["id"] for m in older) and len(older) >= 1)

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

        # ---------------- 写文件审批 ----------------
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
        arts = client.get("/api/artifacts").json()
        art = next((a for a in arts if "验收表" in (a.get("title") or "") or "验收表" in (a.get("path") or "")), None)
        check("产物生成并登记", code == 200 and art is not None, str(arts)[:200])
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

        # ---------------- 删除会话清理 ----------------
        r = client.post("/api/sessions", json={"title": "待删除"})
        dsid = r.json()["id"]
        stream_chat(client, dsid, "你好")
        client.put(f"/api/sessions/{dsid}/budget", json={"limit": 5000})
        check("删除会话", client.delete(f"/api/sessions/{dsid}").status_code == 204)
        check("删除后消息不可访问", client.get(f"/api/sessions/{dsid}/messages").status_code == 404)
        check("删除后上下文不可访问", client.get(f"/api/sessions/{dsid}/context").status_code == 404)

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
