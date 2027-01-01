"""安全检测工具：主动扫描个人信息、评估一次拟执行操作的风险。"""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from app.core import risk_guard
from app.core.workspace import load_roots, resolve_in_roots
from app.tools.base import ToolSpec, register
from app.tools.result import fail, ok

MAX_SCAN_CHARS = 100_000


class PiiScanArgs(BaseModel):
    text: str = Field(default="", description="要检查的文本，留空则配合 path 读取文件")
    path: str = Field(default="", description="可选，工作区内的文件路径（相对工作区根目录）")


def _read_text(path: str, roots: list[Path]) -> str:
    p = resolve_in_roots(path, roots)
    if not p.is_file():
        raise ValueError(f"不是文件：{path}")
    if p.stat().st_size > 2_000_000:
        raise ValueError("文件超过 2MB，请改用分段文本检查")
    if p.suffix.lower() == ".docx":
        from docx import Document

        doc = Document(str(p))
        parts = [para.text for para in doc.paragraphs]
        for table in doc.tables:
            for row in table.rows:
                parts.extend(cell.text for cell in row.cells)
        return "\n".join(parts)
    if p.suffix.lower() in (".xlsx", ".xlsm"):
        from openpyxl import load_workbook

        wb = load_workbook(str(p), read_only=True, data_only=True)
        parts: list[str] = []
        for ws in wb.worksheets:
            for row in ws.iter_rows(values_only=True):
                parts.append(" ".join(str(v) for v in row if v is not None))
        wb.close()
        return "\n".join(parts)
    return p.read_text(encoding="utf-8", errors="replace")


async def pii_scan_handler(args: PiiScanArgs) -> str:
    text = args.text or ""
    if args.path.strip():
        if text.strip():
            return fail("text 与 path 只能填一个", code="invalid_args")
        try:
            _, roots = await load_roots()
            text = await asyncio.to_thread(_read_text, args.path.strip(), roots)
        except Exception as exc:  # noqa: BLE001
            return fail(f"读取失败：{exc}", code="invalid_args" if "路径" in str(exc) else "read_failed")
    if not text.strip():
        return fail("请提供 text 或 path", code="invalid_args")
    masked, findings = risk_guard.scan_pii(text[:MAX_SCAN_CHARS])
    total = sum(f["count"] for f in findings)
    if not findings:
        return ok("未检测到身份证、手机号、邮箱、银行卡或密钥等个人信息", {"count": 0, "findings": []})
    labels = "、".join(f"{f['label']}×{f['count']}（{f['sample']}）" for f in findings)
    return ok(
        f"检测到 {total} 处个人信息：{labels}。对外发送前请先脱敏或征得用户确认。",
        {"count": total, "findings": findings, "masked_preview": masked[:1200]},
    )


class RiskAssessArgs(BaseModel):
    tool: str = Field(description="要评估的工具名，如 http_request、fs_delete、python_exec")
    args: dict[str, Any] = Field(default_factory=dict, description="拟传给该工具的参数字典")


async def risk_assess_handler(args: RiskAssessArgs) -> str:
    result = await risk_guard.assess(args.tool, args.args or {})
    if result.hard_block:
        return ok(f"高风险，系统层已拦截：{result.block_reason}", {"risk": result.public(), "blocked": True})
    if result.needs_confirm:
        return ok(
            f"需用户确认：{result.summary}",
            {"risk": result.public(), "blocked": False, "needs_confirm": True},
        )
    return ok("未触发风险规则，可按正常流程执行", {"risk": result.public(), "blocked": False, "needs_confirm": False})


def register_risk_tools() -> None:
    register(
        ToolSpec(
            name="pii_scan",
            display_name="个人信息扫描",
            description="扫描一段文本或工作区文件里的身份证号、手机号、邮箱、银行卡号与密钥/口令，返回命中类型、数量与脱敏预览；只读，不修改文件。准备把内容发到网络、填入网页表单或交付给第三方前可先调用。",
            category="security",
            args_model=PiiScanArgs,
            handler=pii_scan_handler,
            default_enabled=True,
            danger=False,
        )
    )
    register(
        ToolSpec(
            name="risk_assess",
            display_name="操作风险评估",
            description=(
                "在执行某个工具前预评估它的风险（危险操作、越权与越界访问、个人信息泄露、外发数据防泄漏），"
                "传入 tool 与拟用的 args 字典，返回系统级硬拦截原因或是否需要用户确认；只读，不执行目标工具。"
                "适合外发文本前自查、或解释某操作为什么被拦截；本地读写与编辑文档不受 PII 限制。失败 code=invalid_args。"
            ),
            category="security",
            args_model=RiskAssessArgs,
            handler=risk_assess_handler,
            default_enabled=True,
            danger=False,
        )
    )


register_risk_tools()
