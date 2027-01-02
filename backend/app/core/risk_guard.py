"""风险守卫：危险操作预警、越权越界拦截、个人信息（PII）识别与外发防泄漏。

设计原则：
- PII 检测只在「对外发送」与「联网工具输出回传模型」环节生效，本地读写/编辑简历不拦截、不脱敏；
- 越界路径、内网地址、危险命令属于系统级硬边界，直接拒绝，不交给用户批准；
- 其余命中风险统一弹确认卡片（同意在左、拒绝在右），卡片只展示脱敏后的片段；
- 已有自身审批闸门的工具不重复弹卡，由 RunContext.risk_hint 将风险提示合并进原有卡片。
"""
from __future__ import annotations

import ipaddress
import json
import re
import socket
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

# ---------------------------------------------------------------------------
# PII 识别与脱敏
# ---------------------------------------------------------------------------

_ID_WEIGHTS = (7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2)
_ID_CHECK = "10X98765432"


def _valid_id_card(s: str) -> bool:
    if len(s) != 18 or not s[:17].isdigit():
        return False
    total = sum(int(s[i]) * _ID_WEIGHTS[i] for i in range(17))
    return s[17].upper() == _ID_CHECK[total % 11]


def _valid_luhn(s: str) -> bool:
    if not s.isdigit() or not (16 <= len(s) <= 19):
        return False
    total = 0
    for i, ch in enumerate(reversed(s)):
        n = int(ch)
        if i % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


PII_PATTERNS: list[tuple[str, str, re.Pattern[str], Any]] = [
    (
        "id_card",
        "身份证号",
        re.compile(r"(?<!\d)([1-9]\d{5}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx])(?!\d)"),
        _valid_id_card,
    ),
    (
        "phone",
        "手机号",
        re.compile(r"(?<!\d)(1[3-9]\d{9})(?!\d)"),
        None,
    ),
    (
        "email",
        "邮箱",
        re.compile(r"\b([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})\b"),
        None,
    ),
    (
        "bank_card",
        "银行卡号",
        re.compile(r"(?<!\d)(\d{16,19})(?!\d)"),
        _valid_luhn,
    ),
    (
        "secret",
        "密钥/口令",
        re.compile(
            r"(?:sk-[A-Za-z0-9_\-]{16,}|AKIA[0-9A-Z]{16}|ghp_[A-Za-z0-9]{20,}|"
            r"Bearer\s+[A-Za-z0-9._\-]{16,}|"
            r"(?:api[_-]?key|secret|password|token)\s*[:=]\s*[\"']?[^\s\"',;]{6,})",
            re.IGNORECASE,
        ),
        None,
    ),
]


def mask_value(kind: str, value: str) -> str:
    """生成只保留首尾少量字符的脱敏示例，用于卡片展示与审计。"""
    if kind == "phone":
        return value[:3] + "****" + value[-4:]
    if kind == "email":
        name, _, domain = value.partition("@")
        return (name[:2] if name else "") + "***@" + domain
    if kind == "id_card":
        return value[:6] + "********" + value[-4:]
    if kind == "bank_card":
        return "****" + value[-4:]
    if kind == "secret":
        return value[:4] + "****" + value[-2:] if len(value) > 8 else "****"
    return "***"


def scan_pii(text: str | None, *, max_chars: int = 200_000) -> tuple[str, list[dict[str, Any]]]:
    """返回 (脱敏文本, 命中列表)。命中项只含类型、数量与掩码示例，不含原文。"""
    src = (text or "")[:max_chars]
    if not src:
        return "", []
    findings: list[dict[str, Any]] = []
    masked = src
    for kind, label, pattern, validator in PII_PATTERNS:
        count = 0
        sample = ""
        hits: list[str] = []

        def _sub(m: re.Match[str]) -> str:
            nonlocal count, sample
            raw = m.group(1) if pattern.groups else m.group(0)
            if validator is not None and not validator(raw):
                return m.group(0)
            count += 1
            if not sample:
                sample = mask_value(kind, raw)
            hits.append(m.group(0))
            return f"【{label}已脱敏】"

        masked = pattern.sub(_sub, masked)
        if count:
            findings.append({"type": kind, "label": label, "count": count, "sample": sample})
    return masked, findings


# ---------------------------------------------------------------------------
# 边界与外发判定
# ---------------------------------------------------------------------------

_LOCAL_HOST_RE = re.compile(
    r"^(?:localhost|127\..*|10\..*|192\.168\..*|169\.254\..*|0\..*|::1|\[::1\]|"
    r"172\.(?:1[6-9]|2\d|3[01])\..*|.*\.(?:local|internal|lan|home))$",
    re.IGNORECASE,
)

PATH_ARG_KEYS = ("path", "src", "dst", "target", "output", "file", "file_path", "save_path", "abs_path")
URL_ARG_KEYS = ("url", "base_url", "endpoint")
OUTBOUND_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def is_private_url(url: str) -> str:
    """返回拒绝原因；公网地址返回空串。先按字面判断，再尝试 DNS 解析。"""
    try:
        p = urlparse(url)
    except Exception:  # noqa: BLE001
        return "地址格式无法解析"
    if p.scheme not in ("http", "https"):
        return "只支持 http / https 地址"
    host = (p.hostname or "").lower()
    if not host:
        return "地址缺少主机名"
    if _LOCAL_HOST_RE.match(host):
        return f"拒绝访问内网或本机地址：{host}"
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        if (
            ip.is_private or ip.is_loopback or ip.is_link_local
            or ip.is_reserved or ip.is_multicast or ip.is_unspecified
        ):
            return f"拒绝访问本机或内网地址：{host}"
        return ""
    try:
        infos = socket.getaddrinfo(host, p.port or (443 if p.scheme == "https" else 80), proto=socket.IPPROTO_TCP)
    except OSError:
        return ""  # 离线或域名不可解析时不误判，交给工具自身处理
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if (
            ip.is_private or ip.is_loopback or ip.is_link_local
            or ip.is_reserved or ip.is_multicast or ip.is_unspecified
        ):
            return f"拒绝访问内网或保留地址：{host} -> {ip}"
    return ""


def _collection_text(value: Any, depth: int = 0) -> str:
    """把工具参数里的文本字段拼起来用于扫描，避免把整个 args JSON 里无关键名也当正文。"""
    if depth > 4 or value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, (int, float, bool)):
        return ""
    if isinstance(value, dict):
        parts: list[str] = []
        for k, v in value.items():
            kl = str(k).lower()
            if kl in ("headers", "args", "operations", "cells", "rows"):
                continue
            parts.append(_collection_text(v, depth + 1))
        return "\n".join(parts)
    if isinstance(value, list):
        return "\n".join(_collection_text(v, depth + 1) for v in value[:50])
    return ""


async def _path_escape(args: dict[str, Any], tool_name: str = "") -> str:
    """检查绝对路径参数是否越出授权目录白名单；相对路径视为工作区内路径。

    app_launch 的 target 是要启动的程序名/可执行文件路径，不是工作区文件路径；
    它由工具自身校验（命令行宿主黑名单 + 非别名/带参数逐次确认），这里不做工作区越界硬拦截。
    """
    from app.core.config import settings
    try:
        from app.core.workspace import load_roots
        _, roots = await load_roots()
    except Exception:  # noqa: BLE001
        # 白名单读取失败时退回默认工作区，绝不静默放行绝对路径检查
        roots = [settings.workspace_dir.resolve()]
    for key in PATH_ARG_KEYS:
        if tool_name == "app_launch" and key == "target":
            continue
        raw = args.get(key)
        if not isinstance(raw, str) or not raw.strip():
            continue
        p = Path(raw.strip()).expanduser()
        if not p.is_absolute():
            continue
        try:
            resolved = p.resolve()
        except OSError:
            continue
        if not any(_within(resolved, r) for r in roots):
            return f"路径越过授权目录：{raw}"
    return ""


def _within(path: Path, root: Path) -> bool:
    import os
    try:
        p = os.path.normcase(str(path.resolve()))
        r = os.path.normcase(str(root.resolve()))
        return p == r or p.startswith(r + os.sep)
    except OSError:
        return False


# ---------------------------------------------------------------------------
# 风险评估
# ---------------------------------------------------------------------------

KIND_LABELS = {
    "dangerous_operation": "危险操作",
    "pii_leak": "个人信息泄露",
    "boundary_violation": "越权与越界访问",
    "data_exfiltration": "外发数据防泄漏",
}


@dataclass
class RiskAssessment:
    tool: str
    level: str = "safe"  # safe / notice / warn / high
    kinds: list[str] = field(default_factory=list)
    findings: list[dict[str, Any]] = field(default_factory=list)
    hard_block: bool = False
    block_reason: str = ""
    title: str = ""
    summary: str = ""
    preview: str = ""
    pii_detected: bool = False

    def public(self) -> dict[str, Any]:
        return {
            "tool": self.tool,
            "level": self.level,
            "kinds": self.kinds,
            "kind_labels": [KIND_LABELS.get(k, k) for k in self.kinds],
            "findings": self.findings,
            "preview": self.preview,
            "pii_detected": self.pii_detected,
        }

    @property
    def needs_confirm(self) -> bool:
        return not self.hard_block and self.level in ("warn", "high")


def _add_kind(a: RiskAssessment, kind: str) -> None:
    if kind not in a.kinds:
        a.kinds.append(kind)


async def assess(tool_name: str, args: dict[str, Any]) -> RiskAssessment:
    """在工具执行前评估风险；纯本地规则，不调用模型，不出本机。"""
    a = RiskAssessment(tool=tool_name)
    args = args or {}

    # 1) 越权与越界访问（系统级硬拒绝）
    escape = await _path_escape(args, tool_name)
    if escape:
        a.hard_block = True
        a.level = "high"
        a.block_reason = escape
        _add_kind(a, "boundary_violation")
        a.title = "已拦截越界访问"
        a.summary = escape
        return a

    for key in URL_ARG_KEYS:
        url = args.get(key)
        if isinstance(url, str) and url.strip():
            reason = is_private_url(url)
            if reason:
                a.hard_block = True
                a.level = "high"
                a.block_reason = reason
                _add_kind(a, "boundary_violation")
                a.title = "已拦截内网地址访问"
                a.summary = reason
                return a

    if tool_name == "shell_exec":
        try:
            from app.tools.shell_tool import DANGER_PATTERNS, _strip_quoted
            cmd = " ".join(str(args.get("command") or "").split())
            unquoted = _strip_quoted(cmd)
            for pattern, reason in DANGER_PATTERNS:
                if re.search(pattern, unquoted, re.IGNORECASE):
                    a.hard_block = True
                    a.level = "high"
                    a.block_reason = f"危险命令被拒绝：{reason}"
                    _add_kind(a, "boundary_violation")
                    a.title = "已拦截危险命令"
                    a.summary = a.block_reason
                    return a
        except Exception:  # noqa: BLE001
            pass

    # 2) 危险操作（已有审批的工具通过 risk_hint 合并提示，无审批的工具在此弹卡片）
    danger_tools = {
        "fs_delete": ("删除文件或目录", "high"),
        "fs_move": ("移动/重命名文件", "warn"),
        "shell_exec": ("执行系统命令", "high"),
        "desktop_input": ("操作鼠标与键盘输入", "warn"),
    }
    if tool_name in danger_tools:
        _, lv = danger_tools[tool_name]
        _add_kind(a, "dangerous_operation")
        a.level = lv
    if tool_name == "desktop_window" and str(args.get("action") or "").lower() in ("close", "kill"):
        _add_kind(a, "dangerous_operation")
        a.level = "warn"
    if tool_name == "fs_write" and str(args.get("mode") or "").lower() == "overwrite":
        _add_kind(a, "dangerous_operation")
        a.level = "warn"
    if tool_name == "create_artifact" and str(args.get("mode") or "").lower() == "overwrite":
        _add_kind(a, "dangerous_operation")
        a.level = "warn"
    # 普通 Python 计算/文档处理免审批；只有代码里出现网络外发或强制删除才预警
    if tool_name == "python_exec":
        code = str(args.get("code") or "")
        if re.search(r"\b(?:requests|httpx|urllib|http\.client|socket)\b|\b(?:shutil\.rmtree|os\.remove|os\.unlink)\b", code):
            _add_kind(a, "dangerous_operation")
            a.level = "high"

    # 3) 外发数据防泄漏 + 个人信息泄露（仅外发环节，本地读写/编辑不触发）
    outbound_text = ""
    if tool_name == "http_request":
        method = str(args.get("method") or "GET").upper()
        if method in OUTBOUND_METHODS or args.get("body"):
            _add_kind(a, "data_exfiltration")
            outbound_text = "\n".join(str(args.get(k) or "") for k in ("url", "body", "headers"))
            if method in OUTBOUND_METHODS:
                a.level = "high"
    elif tool_name == "browser_type":
        _add_kind(a, "data_exfiltration")
        outbound_text = _collection_text(args)
        a.level = "warn"
    elif tool_name == "browser_click":
        selector = " ".join(str(args.get(k) or "") for k in ("selector", "text")).lower()
        if any(k in selector for k in ("submit", "send", "提交", "发送", "上传")):
            _add_kind(a, "data_exfiltration")
            outbound_text = _collection_text(args)
            a.level = "warn"
    elif tool_name == "desktop_input" and str(args.get("action") or "") == "type":
        outbound_text = str(args.get("text") or "")
        _add_kind(a, "data_exfiltration")

    if outbound_text:
        masked, pii = scan_pii(outbound_text)
        if pii:
            _add_kind(a, "pii_leak")
            a.pii_detected = True
            a.level = "high"
            a.findings.extend(pii)
            # 预览只保留脱敏文本，避免卡片本身泄露原文
            a.preview = masked[:400]

    if a.level == "safe":
        return a

    kinds_text = "、".join(KIND_LABELS.get(k, k) for k in a.kinds)
    pii_note = ""
    if a.pii_detected:
        items = "、".join(f"{f['label']}×{f['count']}（{f['sample']}）" for f in a.findings)
        pii_note = f"检测到个人信息：{items}；发送前请确认是否允许。"
    a.title = f"风险预警 · {kinds_text}"
    a.summary = pii_note or f"即将执行「{tool_name}」，涉及{kinds_text}，请确认是否继续。"
    if a.preview and not pii_note:
        a.summary += f" 内容预览：{a.preview[:160]}"
    return a


# 联网类工具的输出会回传给模型，只在这一回传环节脱敏外部 PII；
# 本地文件读取（fs_read / docx_edit 等）保持原样，避免影响本地改简历。
OUTBOUND_OUTPUT_TOOLS = {"http_request", "browser_open", "browser_extract", "web_search"}


def mask_output_for_model(tool_name: str, text: str) -> tuple[str, list[dict[str, Any]]]:
    """联网工具输出回传模型前脱敏 PII；返回 (处理结果, 命中列表)。"""
    if tool_name not in OUTBOUND_OUTPUT_TOOLS or not text:
        return text, []
    return scan_pii(text)
