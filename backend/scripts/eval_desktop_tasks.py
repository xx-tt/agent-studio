"""桌面任务批量评测脚本（M5）：通过 desktop_task_runner.run_task 跑任务集，产出 JSON 与 summary.csv。

用法（在 backend 目录下执行）：
    python scripts/eval_desktop_tasks.py --tasks scripts/eval_tasks.json
    python scripts/eval_desktop_tasks.py --tasks scripts/eval_tasks.json --runs 3 --mode ours
    python scripts/eval_desktop_tasks.py --only A --out backend/eval_results/20270102
    python scripts/eval_desktop_tasks.py --only A --mode no_verify --yes

要点：
- 模型配置从数据库取（与 api/chat.py:_resolve_target 相同：ModelConfig.kind=="chat"，is_default 优先）；
  数据目录由环境变量 AGENT_DATA_DIR 决定（不设则是项目根的 data/）。
- 每条任务：清理本次运行遗留的同名进程 → run_task（默认 allow_write=True）→ 独立跑一次任务级
  final_check（verify_condition）→ success = report.success 且 final_ok。
- 进程清理只杀「本次运行启动的」（PID 不在脚本启动时的基线快照里）；基线里已有的同名进程
  （可能是用户自己开着的窗口）一律保留，并在控制台提示。
- 输出：<out>/<task_id>.json（--runs>1 时为 <task_id>_r{k}.json），<out>/summary.csv（追加）。
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

SUMMARY_HEADER = [
    "task_id",
    "category",
    "mode",
    "run",
    "success",
    "steps",
    "retries",
    "replans",
    "vlm_calls",
    "approvals",
    "elapsed_ms",
]

MODES = ("ours", "no_verify", "no_router", "no_replan")


# ---------------------------------------------------------------------------
# 命令行
# ---------------------------------------------------------------------------


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="桌面任务批量评测（M5）")
    ap.add_argument(
        "--tasks",
        default=str(Path(__file__).with_name("eval_tasks.json")),
        help="任务集 JSON 路径（默认脚本同目录 eval_tasks.json）",
    )
    ap.add_argument("--runs", type=int, default=1, help="每条任务重复运行次数（默认 1）")
    ap.add_argument(
        "--mode",
        choices=list(MODES),
        default="ours",
        help="ours 全开；no_verify / no_router / no_replan 只关对应消融开关",
    )
    ap.add_argument(
        "--only",
        default="",
        help="只跑指定类别或 ID 前缀（逗号分隔，如 A 或 A,C 或 B1）",
    )
    ap.add_argument(
        "--out",
        default="",
        help="输出目录；默认 backend/eval_results/<yyyymmdd>/",
    )
    ap.add_argument("--readonly", action="store_true", help="allow_write=False（键鼠类 high 风险操作会被拒绝）")
    ap.add_argument("--yes", action="store_true", help="跳过开始前的 3 秒提示直接开始")
    return ap.parse_args(argv)


def ablation_switch(mode: str) -> dict[str, Any]:
    if mode == "ours":
        return {}
    if mode == "no_verify":
        return {"enable_verify": False}
    if mode == "no_router":
        return {"enable_router": False}
    if mode == "no_replan":
        return {"enable_replan": False}
    raise ValueError(f"未知 mode：{mode}")


# ---------------------------------------------------------------------------
# 进程快照与清理（只清理本次运行启动的进程）
# ---------------------------------------------------------------------------


def list_procs() -> dict[str, set[int]]:
    """返回 {小写进程名: {pid...}}（tasklist CSV）。"""
    try:
        r = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, timeout=20)
    except Exception:  # noqa: BLE001
        return {}
    text = (r.stdout or b"").decode("gbk", "replace")
    out: dict[str, set[int]] = {}
    for row in csv.reader(text.splitlines()):
        if len(row) < 2:
            continue
        name = row[0].strip().lower()
        if not name.endswith(".exe"):
            continue
        try:
            pid = int(row[1].strip())
        except ValueError:
            continue
        out.setdefault(name, set()).add(pid)
    return out


def _owned_pids(names: list[str], baseline: dict[str, set[int]]) -> list[tuple[str, int]]:
    cur = list_procs()
    todo: list[tuple[str, int]] = []
    for name in sorted({str(n).strip().lower() for n in names if str(n).strip()}):
        for pid in sorted(cur.get(name, set()) - baseline.get(name, set())):
            todo.append((name, pid))
    return todo


def kill_owned(names: list[str], baseline: dict[str, set[int]]) -> list[tuple[str, int]]:
    """强杀「基线之外」的同名进程（即本次运行启动的）；最多三轮，等进程真正退出。"""
    killed: list[tuple[str, int]] = []
    for _ in range(3):
        todo = _owned_pids(names, baseline)
        if not todo:
            break
        for _name, pid in todo:
            try:
                subprocess.run(
                    ["taskkill", "/PID", str(pid), "/T", "/F"],
                    capture_output=True,
                    timeout=20,
                )
            except Exception:  # noqa: BLE001
                pass
            if (_name, pid) not in killed:
                killed.append((_name, pid))
        time.sleep(0.6)
    return killed


# ---------------------------------------------------------------------------
# 记事本会话状态（Win11 记事本 TabState）
# 记事本退出时会把草稿/标签写进 TabState，下次启动自动恢复：窗口标题变成上次内容、启动后窗口还会重建，
# 评测起点会不稳定。涉及 notepad.exe 的任务开始前清空（首次清空前整份备份到 <out>/_notepad_tabstate_backup/）。
# ---------------------------------------------------------------------------

_TABSTATE_DIR = (
    Path(os.environ.get("LOCALAPPDATA", "")) / "Packages" / "Microsoft.WindowsNotepad_8wekyb3d8bbwe" / "LocalState" / "TabState"
)


def reset_notepad_state(out_dir: Path) -> int:
    """清空记事本 TabState（首次清空前备份到 out_dir/_notepad_tabstate_backup）；返回清掉的文件数。"""
    try:
        if not _TABSTATE_DIR.exists():
            return 0
        files = [p for p in _TABSTATE_DIR.glob("*") if p.is_file()]
        if not files:
            return 0
        backup = out_dir / "_notepad_tabstate_backup"
        if not backup.exists():
            backup.mkdir(parents=True, exist_ok=True)
            for p in files:
                try:
                    shutil.copy2(p, backup / p.name)
                except OSError:
                    pass
        n = 0
        for p in files:
            try:
                p.unlink()
                n += 1
            except OSError:
                pass
        return n
    except Exception:  # noqa: BLE001 —— 清理失败不阻断评测
        return 0


# ---------------------------------------------------------------------------
# 模型目标（与 api/chat.py:_resolve_target 同源）
# ---------------------------------------------------------------------------


async def resolve_target():
    from sqlalchemy import select

    from app.core.config import settings
    from app.core.security import decrypt_secret
    from app.db.models import ModelConfig
    from app.db.session import SessionLocal
    from app.llm.gateway import ChatTarget

    async with SessionLocal() as db:
        cfg = (
            await db.execute(
                select(ModelConfig)
                .where(ModelConfig.kind == "chat")
                .order_by(ModelConfig.is_default.desc(), ModelConfig.id.asc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if cfg is not None:
            return ChatTarget(
                base_url=cfg.base_url,
                api_key=decrypt_secret(cfg.api_key_enc),
                model=cfg.model,
            )
    if settings.llm_api_key:
        return ChatTarget(
            base_url=settings.llm_base_url,
            api_key=settings.llm_api_key,
            model=settings.llm_model,
        )
    return None


# ---------------------------------------------------------------------------
# 单条任务
# ---------------------------------------------------------------------------


def make_eval_approver():
    """评测用审批策略：与 AutoApprover 相同，额外对联网访问（kind=network, risk=high）代为同意。

    C 类无头浏览器任务必须访问 example.com / github.com，而 browser_open 对每个新域名走
    ctx.ask(kind="network", risk="high")；默认 AutoApprover 会把所有非键鼠/窗口的 high 一律拒绝，
    评测脚本在此以「代用户同意」的注入 approver 放行联网（审批闸门仍会走 ctx.ask 并计数）。
    """
    from app.core.desktop_task_runner import AutoApprover

    class EvalApprover(AutoApprover):
        async def decide(self, *, kind: str, risk: str, allow_write: bool, payload: dict[str, Any]):
            if kind == "network" and risk == "high":
                return {"decision": "approve", "auto": True, "policy": "eval_network"}
            return await super().decide(
                kind=kind, risk=risk, allow_write=allow_write, payload=payload
            )

    return EvalApprover()


async def run_single(
    task: dict[str, Any],
    *,
    mode: str,
    run_idx: int,
    target: Any,
    allow_write: bool,
):
    from app.core.desktop_task_runner import run_task
    from app.core.verifier import verify_condition

    tid = str(task.get("id") or "")
    switch = ablation_switch(mode)
    report = await run_task(
        str(task.get("instruction") or ""),
        available_tools=list(task.get("allowed_tools") or []),
        target=target,
        task_id=f"eval-{tid}-{mode}-r{run_idx}",
        max_steps=int(task.get("max_steps") or 10),
        allow_write=bool(allow_write),
        approver=make_eval_approver(),
        **switch,
    )

    fc = task.get("final_check") or {}
    kind = str(fc.get("kind") or "none")
    value = str(fc.get("value") or "")
    window = str(fc.get("window") or "")
    final_ok = False
    reason = ""
    try:
        vr = await verify_condition(kind, value, window=window, timeout=3.0)
        final_ok = bool(vr.verified)
        reason = str(vr.reason or "")[:300]
    except Exception as exc:  # noqa: BLE001
        reason = f"final_check 异常：{type(exc).__name__}: {str(exc)[:160]}"
    final_check = {"kind": kind, "value": value, "window": window, "ok": final_ok, "reason": reason}
    return report, final_check


def append_summary(out_dir: Path, row: dict[str, Any]) -> None:
    path = out_dir / "summary.csv"
    is_new = (not path.exists()) or path.stat().st_size == 0
    with path.open("a", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=SUMMARY_HEADER)
        if is_new:
            w.writeheader()
        w.writerow({k: row.get(k, "") for k in SUMMARY_HEADER})


def write_task_json(out_dir: Path, tid: str, run_idx: int, runs: int, payload: dict[str, Any]) -> Path:
    name = f"{tid}.json" if runs == 1 else f"{tid}_r{run_idx}.json"
    path = out_dir / name
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------


def _resolve_tasks_path(raw: str) -> Path:
    p = Path(raw)
    if p.is_absolute():
        return p
    for base in (Path.cwd(), BACKEND, Path(__file__).resolve().parent):
        cand = base / p
        if cand.exists():
            return cand
    return p


def _load_tasks(path: Path, only: list[str]) -> list[dict[str, Any]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise SystemExit(f"任务集格式错误（应为 JSON 数组）：{path}")
    tasks = [t for t in data if isinstance(t, dict) and t.get("id")]
    if only:
        pref = [x.strip().lower() for x in only if x.strip()]
        tasks = [
            t
            for t in tasks
            if any(
                str(t.get("id", "")).lower().startswith(p)
                or str(t.get("category", "")).lower() == p
                for p in pref
            )
        ]
    return tasks


async def amain(args: argparse.Namespace) -> int:
    from app.core.config import settings

    tasks_path = _resolve_tasks_path(args.tasks)
    if not tasks_path.exists():
        print(f"找不到任务集：{tasks_path}", flush=True)
        return 2
    only = [x for x in str(args.only or "").split(",") if x.strip()]
    tasks = _load_tasks(tasks_path, only)
    if not tasks:
        print("没有匹配的任务（检查 --only / 任务集文件）", flush=True)
        return 2

    if args.out:
        out_dir = Path(args.out).expanduser().resolve()
    else:
        out_dir = BACKEND / "eval_results" / datetime.now().strftime("%Y%m%d")
    out_dir.mkdir(parents=True, exist_ok=True)

    target = await resolve_target()
    print(f"数据目录：{settings.data_dir}", flush=True)
    print(f"任务集：{tasks_path}（{len(tasks)} 条）  模式：{args.mode}  runs={args.runs}", flush=True)
    print(f"输出目录：{out_dir}", flush=True)
    if target is None:
        print("未找到 chat 模型配置（数据库 model_configs 里没有 kind=chat 且未配置 AGENT_LLM_API_KEY）", flush=True)
        return 2
    print(f"模型：{target.model} @ {target.base_url}", flush=True)

    allow_write = not args.readonly
    if not allow_write:
        print("只读模式（--readonly）：allow_write=False，B/D 类键鼠操作会被审批策略拒绝", flush=True)

    print("审批策略：AutoApprover + 评测联网放行（kind=network 的 high 由评测脚本代为同意）", flush=True)
    if not args.yes:
        print(
            "注意：评测会真实启动应用并向当前前台窗口输入文字（B/D 类），运行期间请不要移动鼠标或键盘。3 秒后开始…",
            flush=True,
        )
        await asyncio.sleep(3)

    all_names = sorted({str(n).lower() for t in tasks for n in (t.get("cleanup") or []) if str(n).strip()})
    procs = list_procs()
    baseline: dict[str, set[int]] = {n: set(procs.get(n, set())) for n in all_names if procs.get(n)}
    if baseline:
        print(
            "基线快照：已存在（非本次启动，将在整个评测期间保留）的同名进程："
            + "，".join(f"{n}({len(pids)})" for n, pids in baseline.items()),
            flush=True,
        )

    from app.core.desktop_task_runner import RunReport

    results: list[dict[str, Any]] = []
    runs = max(1, int(args.runs))
    tabstate_noted = False
    for run_idx in range(1, runs + 1):
        for task in tasks:
            tid = str(task["id"])
            category = str(task.get("category") or "")
            cleanup_names = [str(x) for x in (task.get("cleanup") or [])]
            # 任务前冷启动：清掉本次运行遗留的同名进程
            kill_owned(cleanup_names, baseline)
            if any(n.strip().lower() == "notepad.exe" for n in cleanup_names):
                cleared = reset_notepad_state(out_dir)
                if cleared and not tabstate_noted:
                    print(
                        f"记事本会话状态：已备份并清空 TabState（{cleared} 个文件），避免上次草稿恢复干扰评测起点",
                        flush=True,
                    )
                    tabstate_noted = True
            await asyncio.sleep(0.8)
            report = None
            final_check: dict[str, Any] = {"kind": "", "value": "", "window": "", "ok": False, "reason": ""}
            try:
                report, final_check = await run_single(
                    task, mode=args.mode, run_idx=run_idx, target=target, allow_write=allow_write
                )
            except Exception as exc:  # noqa: BLE001 —— 兜底：单条任务异常不中断整批评测
                report = RunReport(
                    task_id=f"eval-{tid}-{args.mode}-r{run_idx}",
                    goal=str(task.get("instruction") or ""),
                    success=False,
                    error=f"{type(exc).__name__}: {str(exc)[:200]}",
                    final_reason="评测脚本捕获异常",
                )
            finally:
                # 任务后清理本次运行启动的进程，并关闭无头浏览器
                try:
                    kill_owned(cleanup_names, baseline)
                except Exception:  # noqa: BLE001
                    pass
                try:
                    from app.tools import browser_tool

                    await browser_tool.shutdown_browser()
                except Exception:  # noqa: BLE001
                    pass

            final_ok = bool(final_check.get("ok"))
            success = bool(report.success and final_ok)
            payload = {
                "task_id": tid,
                "category": category,
                "mode": args.mode,
                "run": run_idx,
                "success": success,
                "report": report.model_dump(mode="json"),
                "final_check": final_check,
                "instruction": task.get("instruction", ""),
                "allow_write": allow_write,
                "finished_at": datetime.now().isoformat(timespec="seconds"),
            }
            write_task_json(out_dir, tid, run_idx, runs, payload)
            row = {
                "task_id": tid,
                "category": category,
                "mode": args.mode,
                "run": run_idx,
                "success": str(success).lower(),
                "steps": report.steps_executed,
                "retries": report.total_retries,
                "replans": report.replans,
                "vlm_calls": report.vlm_calls,
                "approvals": report.approvals,
                "elapsed_ms": report.elapsed_ms,
            }
            append_summary(out_dir, row)
            tag = "ok" if success else "fail"
            print(
                f"[{tag}] {tid} {args.mode} {run_idx} steps={report.steps_executed} retries={report.total_retries} "
                f"replans={report.replans} vlm={report.vlm_calls} approvals={report.approvals} "
                f"elapsed={report.elapsed_ms}",
                flush=True,
            )
            if not success:
                detail = (
                    f"    report.success={report.success} error={report.error[:120]!r} "
                    f"final_reason={report.final_reason[:160]!r} "
                    f"final_check={final_check.get('kind')}:{final_check.get('value')!r} "
                    f"ok={final_ok} reason={str(final_check.get('reason', ''))[:160]!r}"
                )
                print(detail, flush=True)
            results.append(
                {
                    "task_id": tid,
                    "category": category,
                    "success": success,
                    "elapsed_ms": report.elapsed_ms,
                }
            )

    total = len(results)
    succ = sum(1 for r in results if r["success"])
    cats: dict[str, list[int]] = {}
    for r in results:
        c = cats.setdefault(r["category"] or "-", [0, 0])
        c[1] += 1
        if r["success"]:
            c[0] += 1
    avg_ms = (sum(r["elapsed_ms"] for r in results) / total) if total else 0.0
    cat_txt = "，".join(f"{c} {ok_n}/{n}" for c, (ok_n, n) in sorted(cats.items()))
    print(f"汇总：成功 {succ}/{total}；按类别：{cat_txt}；平均耗时 {avg_ms:.0f} ms", flush=True)
    print(f"结果目录：{out_dir}", flush=True)
    return 0


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    return asyncio.run(amain(args))


if __name__ == "__main__":
    raise SystemExit(main())
