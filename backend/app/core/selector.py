"""
对话里的技能与工具方向预选。

每轮对话前根据用户这句话给一个轻量的方向提示（一行），不直接灌技能全文、不枚举技能目录：
- 识别意图方向（改 Word / 查知识库 / 联网 / 桌面 / 代码等），给出 3-4 个可优先考虑的工具；
- 命中相关技能时只列技能名，需要完整做法由模型自己调用 load_skill；
- 同时把推荐工具排到工具定义前面（只排序不删减，模型仍可调用任何已开启的工具）。

宁可少提示也不乱提示：没有明确方向时不注入任何内容。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Iterable

from sqlalchemy import select

from app.db.models import Skill

# ---------------------------------------------------------------------------
# 技能路由元数据：用途 / 何时调用 / 触发词
# 键可以是 slug（gh_* 技能与代码技能）或技能名称（用户自建的中文技能）。
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SkillRoute:
    use: str
    when: str
    triggers: tuple[str, ...] = ()


_ROUTES: dict[str, SkillRoute] = {
    "gh_an_docx": SkillRoute(
        "Word 文档读写与改已有 .docx，尽量保留原排版",
        "写或改 Word（简历、报告、说明），需要保留字体字号与段落样式时",
        ("docx", "word", "简历", "排版", "字体", "页眉", "页脚", "页码", "改文档", "文档格式", "word文档"),
    ),
    "gh_an_xlsx": SkillRoute(
        "Excel 表格读写、公式、统计与格式",
        "做数据统计、汇总表、清洗 xlsx 或写公式时",
        ("xlsx", "excel", "工作表", "公式", "透视表", "汇总表", "统计表", "表格数据"),
    ),
    "gh_an_pptx": SkillRoute(
        "创建、读取、编辑 .pptx 演示文稿",
        "要做汇报 PPT、改已有幻灯片或调整版式时",
        ("ppt", "pptx", "幻灯片", "演示文稿", "汇报材料", "汇报ppt"),
    ),
    "gh_an_pdf": SkillRoute(
        "PDF 读取、提取文字、合并拆分与生成",
        "要解析 PDF 内容、合并多份 PDF 或导出 PDF 时",
        ("pdf", "合并pdf", "拆分pdf", "提取文字", "扫描件", "ocr"),
    ),
    "gh_an_mcp_builder": SkillRoute(
        "按官方规范编写 MCP 服务与工具接口",
        "接入外部服务、给 Agent 扩展新工具或排查 MCP 连接时",
        ("mcp服务", "mcp 服务", "mcp server", "mcp工具", "mcp 工具", "mcp开发", "mcp 开发", "写一个mcp", "搭一个mcp", "搭建mcp", "搭建 mcp", "接入mcp", "接入 mcp", "model context protocol", "stdio", "json-rpc"),
    ),
    "gh_an_skill_creator": SkillRoute(
        "新建、改进、评测 SKILL.md 格式的技能",
        "要沉淀一个可复用技能或优化技能写法时",
        ("skill.md", "创建技能", "新建技能", "写技能", "技能创建", "技能优化", "skill"),
    ),
    "gh_an_webapp_testing": SkillRoute(
        "用 Playwright 自动点击、截图验证本地网页",
        "前端改完想自动验证交互、查控制台报错时",
        ("playwright", "网页测试", "自动化测试", "前端测试", "浏览器测试", "页面验证", "交互测试", "e2e"),
    ),
    "gh_ao_api_and_interface_design": SkillRoute(
        "设计稳定的接口契约、参数规范与模块边界",
        "设计后端 API、拆分模块职责或定接口规范时",
        ("api设计", "接口设计", "接口契约", "api 设计", "模块边界", "接口规范", "rest", "graphql"),
    ),
    "gh_ao_code_review_and_quality": SkillRoute(
        "多维度代码审查（规范符合度 / 问题影响）",
        "写完代码、提交或合并前想检查质量时",
        ("代码审查", "代码评审", "code review", "审查代码", "检查代码", "代码质量", "代码有没有问题", "代码问题", "审查", "评审", "review"),
    ),
    "gh_ao_debugging_and_error_recovery": SkillRoute(
        "按步骤定位测试失败、构建报错的根因并恢复",
        "测试挂了、构建失败、运行报错需要排查时",
        ("报错", "调试", "排障", "debug", "测试失败", "构建失败", "异常", "崩溃", "不工作", "排查"),
    ),
    "gh_ao_observability_and_instrumentation": SkillRoute(
        "补日志、指标与诊断信息，让运行可追踪",
        "要加日志监控或排查线上行为时",
        ("可观测", "监控", "埋点", "指标", "日志", "observability", "logging", "trace", "telemetry"),
    ),
    "gh_ao_spec_driven_development": SkillRoute(
        "动手前先写清需求、边界与验收标准",
        "需求较复杂、怕直接开工做偏时",
        ("规格", "需求文档", "验收标准", "spec", "需求分析", "prd", "先写规格"),
    ),
    "gh_ar_archify_review": SkillRoute(
        "按价值、成本、影响判断问题值不值得修",
        "待办很多、要排修复优先级时",
        ("值不值得", "优先级", "该不该修", "问题评估", "修复顺序", "成本收益", "排期", "roi"),
    ),
    "gh_ar_simplify_codebase": SkillRoute(
        "去除冗余复杂度，在不改变行为下精简代码",
        "代码越堆越乱、想做一次清理时",
        ("精简代码", "简化代码", "代码精简", "去冗余", "清理代码", "simplify", "简化代码库"),
    ),
    "gh_ar_test_value": SkillRoute(
        "识别慢、脆、重复的测试并给出改法",
        "测试耗时过长、经常不稳定或重复时",
        ("测试太慢", "测试很慢", "测试价值", "不稳定测试", "flaky", "测试误报", "测试优化", "测试太脆"),
    ),
    "gh_cf_security_audit": SkillRoute(
        "多阶段审查代码与 API 的真实漏洞与加固",
        "发布前安全体检、检查注入/越权/密钥泄露时",
        ("安全审计", "安全审查", "漏洞", "安全体检", "安全加固", "注入", "xss", "csrf", "越权", "owasp"),
    ),
    "gh_cv_caveman": SkillRoute(
        "省 token 的极简回答，保留全部技术事实",
        "用户要求简短、说重点、不要客套时",
        ("简短回答", "简短点", "简洁点", "说重点", "省token", "省 token", "别废话", "精简回答", "极简", "caveman"),
    ),
    "gh_cv_caveman_compress": SkillRoute(
        "把长文档或记忆压成紧凑格式，省上下文",
        "项目说明、记忆文件或上下文太长需要压缩时",
        ("压缩文档", "压缩记忆", "压缩上下文", "文档太长", "记忆文件", "上下文太长", "caveman compress"),
    ),
    "gh_cv_verify_and_stop": SkillRoute(
        "对照验收条件确认完成后立即停止，不扩范围",
        "任务已达标、怕 Agent 继续加戏或做多余改动时",
        ("验收条件", "验收即停", "完成后停", "别加戏", "不要扩大范围", "适可而止", "verify and stop", "做完就停"),
    ),
    "gh_mp_codebase_design": SkillRoute(
        "设计深模块：简单接口、丰富实现、降低耦合",
        "规划新模块、拆分接口边界或重构耦合时",
        ("模块设计", "深模块", "接口边界", "拆分模块", "解耦", "codebase design", "模块拆分"),
    ),
    "gh_mp_diagnosing_bugs": SkillRoute(
        "按诊断循环排查难复现问题与性能退化",
        "普通调试解决不了的诡异 Bug、偶发或性能退化时",
        ("难复现", "诡异", "疑难", "偶发", "查不出来", "性能退化", "内存泄漏", "diagnos", "排查bug", "排查 bug"),
    ),
    "gh_mp_domain_modeling": SkillRoute(
        "梳理领域术语与核心概念，统一命名与边界",
        "项目概念混乱、命名不统一或要建领域模型时",
        ("领域建模", "领域模型", "术语", "统一命名", "概念混乱", "领域语言", "domain model", "词汇表"),
    ),
    "gh_mp_grilling": SkillRoute(
        "对方案与决策反复追问直到达成共识",
        "想法不清楚、要压力测试方案或重要选型留档时",
        ("追问", "压力测试", "质疑", "挑战方案", "评审方案", "grill", "想清楚", "决策记录", "选型"),
    ),
    "gh_mp_improve_codebase_architecture": SkillRoute(
        "找出架构摩擦点并输出可视化改进报告",
        "维护久了结构变乱、想系统梳理架构时",
        ("架构改进", "架构梳理", "架构问题", "架构优化", "结构太乱", "重构架构", "架构摩擦", "improve-codebase-architecture"),
    ),
    "gh_mp_tdd": SkillRoute(
        "先写失败测试再实现的红-绿-重构循环",
        "实现核心逻辑、需要测试兜底或修 Bug 先复现时",
        ("tdd", "测试驱动", "先写测试", "红绿", "红-绿", "单元测试", "回归测试", "测试先行"),
    ),
    "gh_ts_design_taste_frontend": SkillRoute(
        "补视觉审美判断与浏览器自检，查间距对齐配色",
        "做完页面想检查视觉是否舒服、排版是否对齐时",
        ("审美", "界面不好看", "视觉检查", "间距", "对齐", "配色", "视觉层次", "design taste"),
    ),
    "gh_ts_taste_copywriting": SkillRoute(
        "用平实语言写页面、按钮与引导文案",
        "写落地页、按钮文字、提示语或改文案时",
        ("文案", "按钮文字", "按钮文案", "引导语", "落地页文案", "提示语", "措辞", "copywriting", "页面文案"),
    ),
    "gh_ui_ui_ux_pro_max": SkillRoute(
        "UI/UX 行业规则：视觉辨识度、可访问性、响应式布局",
        "做界面设计、排版调整、修交互细节或提升视觉时",
        ("ui/ux", "界面设计", "交互设计", "前端设计", "用户体验", "响应式", "可访问性", "视觉设计", "页面布局", "ux", "ui"),
    ),
    "docx_run_audit": SkillRoute(
        "只读体检 .docx 段落 run：整段加粗、字号/颜色/字体混用",
        "改简历或报告等已有 Word 后，检查排版有没有错乱时",
        ("格式体检", "排版检查", "格式检查", "整段加粗", "字体混用", "word体检", "word 体检", "docx体检", "run 结构", "run结构"),
    ),
    "kb_health_check": SkillRoute(
        "只读统计知识库文档/分块/向量覆盖/重复与异常",
        "上传或重建知识库后、排查检索不准时",
        ("知识库体检", "知识库检查", "检索不准", "召回", "向量覆盖", "分块", "索引检查", "知识库健康", "重复文档"),
    ),
    "delivery_file_check": SkillRoute(
        "只读校验交付物文件头、Office 部件完整性与占位文本",
        "生成或修改 Word/PDF/表格/图片后、回复用户前",
        ("交付检查", "文件校验", "交付物校验", "检查交付", "文件完整性", "占位符", "交付前检查", "校验文件", "校验交付"),
    ),
    "Word 保真编辑校验": SkillRoute(
        "改已有 Word 前核对锚点 run 结构，改后调用 skill_docx_run_audit 校验",
        "每次修改简历、报告等已有 .docx 时",
        ("保真编辑", "保留格式", "保留原格式", "原排版", "锚点", "不改格式", "不要改格式", "改简历", "改 word"),
    ),
    "交付前输出自检": SkillRoute(
        "文件生成或修改后调用 skill_delivery_file_check 并回读校验",
        "任何 Word/PDF/表格/图片等文件交付前",
        ("交付前", "输出自检", "交付自检", "完成前检查", "回复前检查"),
    ),
}

# 描述词面匹配时忽略的口语/泛化词（中文二元组与英文词）
_STOP_CN = {
    "帮我", "一下", "这个", "那个", "什么", "怎么", "如何", "可以", "请你", "给我", "我想", "我要",
    "我的", "你的", "一个", "一些", "然后", "并且", "如果", "因为", "所以", "但是", "就是", "不是",
    "现在", "直接", "需要", "进行", "处理", "使用", "问题", "内容", "东西", "事情", "他们", "我们",
    "这些", "那些", "还是", "或者", "以及", "已经", "没有", "不要", "应该", "能够", "比较", "非常",
    "文件", "文档",
}
_STOP_EN = {
    "the", "and", "for", "with", "that", "this", "from", "into", "your", "you", "are", "was", "will",
    "can", "how", "what", "please", "help", "use", "using", "make", "get", "just", "not", "but", "all",
}

_ASCII_RE = re.compile(r"[a-z0-9_]+")
_CJK_SEG_RE = re.compile(r"[^\u4e00-\u9fff]+")
_WORD_BOUNDARY_RE = re.compile(r"^[a-z0-9_+#./ -]+$")


def _tokens(text: str) -> set[str]:
    """英文/数字整词 + 中文二元组，用于描述词面重叠打分。"""
    s = (text or "").lower()
    out: set[str] = set()
    for w in _ASCII_RE.findall(s):
        if len(w) >= 2 and w not in _STOP_EN:
            out.add(w)
    for seg in _CJK_SEG_RE.sub(" ", s).split():
        for i in range(len(seg) - 1):
            bg = seg[i : i + 2]
            if bg not in _STOP_CN:
                out.add(bg)
    return out


def _hit(query_lower: str, keyword: str) -> bool:
    """触发词命中：纯 ASCII 词按边界匹配（避免 word 命中 password），中文按子串匹配。"""
    kw = (keyword or "").lower().strip()
    if not kw:
        return False
    if _WORD_BOUNDARY_RE.match(kw):
        pattern = r"(?<![a-z0-9])" + re.escape(kw) + r"(?![a-z0-9])"
        return re.search(pattern, query_lower) is not None
    return kw in query_lower


# ---------------------------------------------------------------------------
# 技能记录与匹配
# ---------------------------------------------------------------------------


@dataclass
class SkillEntry:
    slug: str
    name: str
    kind: str  # prompt | code
    description: str = ""
    prompt: str = ""
    code: str = ""
    params: list[dict[str, Any]] = field(default_factory=list)
    tools: list[str] = field(default_factory=list)
    enabled: bool = True
    route: SkillRoute | None = None

    @property
    def tool_name(self) -> str:
        return f"skill_{self.slug}" if self.kind == "code" else ""

    @property
    def use(self) -> str:
        if self.route and self.route.use:
            return self.route.use
        return (self.description or self.name or "").strip()

    @property
    def when(self) -> str:
        if self.route and self.route.when:
            return self.route.when
        return (self.description or "").strip()


def _loads(raw: Any, default: Any) -> Any:
    if isinstance(raw, (list, dict)):
        return raw
    try:
        import json

        val = json.loads(raw or "null")
        return val if val is not None else default
    except Exception:  # noqa: BLE001
        return default


def _route_for(slug: str, name: str) -> SkillRoute | None:
    for key in (slug, name):
        if key and key in _ROUTES:
            return _ROUTES[key]
    # 外部技能的 slug 可能被截断到 32 字符，用前缀双向匹配
    for key, route in _ROUTES.items():
        if len(key) < 10 or not slug:
            continue
        if slug.startswith(key) or key.startswith(slug):
            return route
    return None


def entry_from_row(row: Skill) -> SkillEntry:
    params = _loads(getattr(row, "params", "[]"), [])
    tools = _loads(getattr(row, "tools", "[]"), [])
    slug = str(getattr(row, "slug", "") or "")
    name = str(getattr(row, "name", "") or "")
    return SkillEntry(
        slug=slug,
        name=name,
        kind=str(getattr(row, "kind", "prompt") or "prompt"),
        description=str(getattr(row, "description", "") or ""),
        prompt=str(getattr(row, "prompt", "") or ""),
        code=str(getattr(row, "code", "") or ""),
        params=params if isinstance(params, list) else [],
        tools=[str(t) for t in (tools or []) if str(t).strip()] if isinstance(tools, list) else [],
        enabled=bool(getattr(row, "enabled", True)),
        route=_route_for(slug, name),
    )


async def load_entries(db) -> list[SkillEntry]:
    rows = (await db.execute(select(Skill).where(Skill.enabled == True).order_by(Skill.name))).scalars().all()  # noqa: E712
    return [entry_from_row(r) for r in rows]


def score_entry(query: str, entry: SkillEntry) -> tuple[float, bool]:
    """返回 (分数, 是否属于明确命中)。明确命中 = 触发词 / 技能名 / slug 命中；
    没有路由元数据的自定义技能要求在名称+描述上有至少 3 个词面重叠才算明确命中。"""
    q = (query or "").lower()
    if not q:
        return 0.0, False
    score = 0.0
    hits = 0
    if entry.route:
        for kw in entry.route.triggers:
            if _hit(q, kw):
                hits += 1
                score += 3.0
    name_l = (entry.name or "").lower()
    slug_l = (entry.slug or "").lower()
    name_hit = bool(name_l) and name_l in q
    slug_hit = bool(slug_l) and len(slug_l) >= 3 and slug_l in q
    if name_hit:
        score += 6.0
    if slug_hit:
        score += 8.0
    q_tokens = _tokens(query)
    text = " ".join(x for x in (entry.name, entry.description, entry.route.when if entry.route else "") if x)
    overlap = len(q_tokens & _tokens(text)) if q_tokens else 0
    score += min(3.0, overlap * 0.6)
    direct = hits > 0 or name_hit or slug_hit or (not entry.route and overlap >= 3)
    return round(score, 3), bool(direct)


def rank_skills(query: str, entries: Iterable[SkillEntry], *, include_code: bool = True) -> list[tuple[float, bool, SkillEntry]]:
    out: list[tuple[float, bool, SkillEntry]] = []
    for e in entries:
        if not include_code and e.kind == "code":
            continue
        s, direct = score_entry(query, e)
        if s > 0 and (direct or s >= 2.0):
            out.append((s, direct, e))
    out.sort(key=lambda x: (-x[0], 0 if x[2].kind == "prompt" else 1, x[2].name))
    return out


def match_skills(query: str, entries: Iterable[SkillEntry], *, saver: bool = False) -> list[tuple[float, SkillEntry]]:
    """挑出本轮要自动注入的技能：只取明确命中的，最多 2 个；第二个必须同样强。"""
    ranked = [x for x in rank_skills(query, entries) if x[1]]
    if not ranked:
        return []
    picked: list[tuple[float, SkillEntry]] = [(ranked[0][0], ranked[0][2])]
    if not saver and len(ranked) > 1:
        top_score = ranked[0][0]
        second = ranked[1]
        # 第二个技能也要有明确触发（至少一个触发词/名称命中），且不能比第一名弱太多
        if second[0] >= 3.5 and second[0] >= top_score * 0.3:
            picked.append((second[0], second[2]))
    return picked


# ---------------------------------------------------------------------------
# 意图与工具链规则
# ---------------------------------------------------------------------------

_TASK_RULES: tuple[dict[str, Any], ...] = (
    {
        "id": "docx_edit",
        "label": "修改已有 Word（保留原排版）",
        "triggers": (
            ("docx", 5), ("word", 4), ("简历", 4), ("原排版", 4), ("保留格式", 4), ("保留原格式", 4),
            ("排版", 3), ("字体", 2), ("页眉", 2), ("页脚", 2), ("改文档", 3), ("文档格式", 3), ("报告", 1),
        ),
        "tools": ("fs_read", "fs_list", "docx_edit", "skill_docx_run_audit", "skill_delivery_file_check"),
    },
    {
        "id": "artifact_create",
        "label": "生成新交付物",
        "triggers": (
            ("做一份", 3), ("生成", 2), ("新建", 2), ("制作", 2), ("ppt", 5), ("pptx", 5), ("幻灯片", 4),
            ("演示文稿", 4), ("excel", 4), ("xlsx", 4), ("表格", 2), ("pdf", 4), ("导出", 3), ("海报", 4),
            ("图片", 2), ("图表", 2), ("汇总表", 2), ("报告", 2), ("文档", 1),
        ),
        "tools": ("create_artifact", "fs_list", "skill_delivery_file_check", "fs_read"),
    },
    {
        "id": "kb_lookup",
        "label": "查本地知识库",
        "triggers": (
            ("知识库", 5), ("文档里", 3), ("文档中", 3), ("手册", 3), ("资料里", 2), ("检索", 2),
            ("参考来源", 2), ("faq", 3), ("规范里", 2), ("教程", 2), ("查文档", 3),
        ),
        "tools": ("kb_search", "skill_kb_health_check"),
    },
    {
        "id": "web_lookup",
        "label": "联网查资料",
        "triggers": (
            ("搜索", 3), ("搜一下", 3), ("搜下", 3), ("查一下", 2), ("最新", 3), ("新闻", 3), ("网页", 3),
            ("官网", 2), ("联网", 4), ("网上", 3), ("实时", 2), ("价格", 1), ("版本", 1), ("谁是", 1),
        ),
        "tools": ("web_search", "http_request", "browser_open", "browser_extract"),
    },
    {
        "id": "desktop",
        "label": "操作桌面",
        "triggers": (
            ("桌面", 5), ("屏幕", 3), ("窗口", 3), ("鼠标", 4), ("键盘", 4), ("点击", 2),
            ("打开软件", 4), ("操作应用", 3), ("截屏", 3), ("启动", 4), ("打开浏览器", 4),
            ("验证", 2), ("确认是否", 3), ("是否成功", 3),
        ),
        "tools": ("desktop_screenshot", "desktop_ui_tree", "desktop_window", "desktop_input", "app_launch", "task_verify"),
    },
    {
        "id": "vision_local",
        "label": "本地视觉识别（表情 / 人脸）",
        "triggers": (
            ("表情", 4), ("人脸", 4), ("什么表情", 4), ("什么情绪", 4), ("情绪识别", 4), ("表情识别", 4),
            ("什么心情", 3), ("微笑", 2), ("笑脸", 2), ("神色", 2), ("人像", 2), ("照片里", 2), ("图里", 2),
            ("这张图", 2), ("头像", 2), ("情绪", 1), ("识别一下", 1),
        ),
        "tools": ("vision_emotion", "desktop_screenshot", "fs_list"),
    },
    {
        "id": "shell",
        "label": "执行命令",
        "triggers": (
            ("命令", 3), ("终端", 4), ("cmd", 3), ("powershell", 3), ("git", 3), ("npm", 3), ("pip", 2),
            ("安装依赖", 3), ("运行脚本", 3), ("构建", 2), ("编译", 2),
        ),
        "tools": ("shell_exec", "python_exec", "fs_list", "fs_read"),
    },
    {
        "id": "code_data",
        "label": "代码 / 数据处理与计算",
        "triggers": (
            ("python", 4), ("脚本", 3), ("计算", 3), ("统计", 2), ("汇总", 2), ("分析", 2), ("数据", 2), ("csv", 3),
            ("批处理", 3), ("处理数据", 3), ("写代码", 3), ("运行代码", 3), ("验证一下", 2), ("debug", 3),
            ("报错", 2), ("bug", 2),
        ),
        "tools": ("python_exec", "calculator", "fs_read", "fs_write", "fs_list"),
    },
    {
        "id": "code_review",
        "label": "代码审查 / 重构改进",
        "triggers": (
            ("审查", 4), ("review", 4), ("重构", 4), ("代码质量", 4), ("优化代码", 3), ("漏洞", 3),
            ("安全", 2), ("测试", 2), ("架构", 3), ("精简", 3), ("性能", 2), ("可读性", 3),
        ),
        "tools": ("fs_read", "fs_search", "fs_write", "python_exec", "shell_exec"),
    },
    {
        "id": "plan",
        "label": "多步任务先做计划",
        "triggers": (
            ("分步", 2), ("规划", 2), ("计划", 2), ("多步", 2), ("拆解", 2), ("先调研", 2), ("方案", 1),
        ),
        "complex_boost": 4,
        "tools": ("plan_task", "update_plan", "task_memory"),
    },
    {
        "id": "memory",
        "label": "长期记忆",
        "triggers": (
            ("记住", 5), ("以后都", 4), ("偏好", 3), ("我的名字", 3), ("我叫", 3), ("习惯", 2),
            ("回忆", 3), ("之前说过", 3), ("还记得", 3),
        ),
        "tools": ("remember", "recall", "task_memory"),
    },
    {
        "id": "security",
        "label": "隐私与风险检查",
        "triggers": (
            ("脱敏", 5), ("隐私", 4), ("身份证", 4), ("银行卡", 4), ("手机号", 3), ("敏感", 3),
            ("泄露", 4), ("外发", 4), ("密钥", 3), ("api key", 3), ("风险评估", 3), ("安全扫描", 3),
        ),
        "tools": ("pii_scan", "risk_assess", "http_request"),
    },
    {
        "id": "files",
        "label": "文件与目录操作",
        "triggers": (
            ("文件", 2), ("目录", 3), ("文件夹", 3), ("删除", 3), ("移动", 3), ("重命名", 3),
            ("上传", 2), ("下载", 2), ("放在哪", 2), ("列出", 2), ("清理", 2),
        ),
        "tools": ("fs_list", "fs_search", "fs_read", "fs_write", "fs_move", "fs_delete"),
    },
    {
        "id": "skill_manage",
        "label": "技能与工作流",
        "triggers": (("技能", 3), ("工作流", 4), ("skill", 3), ("自动化流程", 3), ("搭建流程", 3)),
        "tools": ("load_skill", "setup_skill", "setup_workflow"),
    },
)

# 兜底工具（没匹配到任何意图时，仍让模型知道最常用的基础工具顺序）
_FALLBACK_TOOLS = ("fs_list", "fs_search", "fs_read")


def match_tasks(query: str, *, complexity: str = "") -> list[tuple[float, dict[str, Any]]]:
    q = (query or "").lower()
    if not q:
        return []
    out: list[tuple[float, dict[str, Any]]] = []
    for rule in _TASK_RULES:
        score = 0.0
        for kw, weight in rule["triggers"]:
            if _hit(q, kw):
                score += float(weight)
        # 系统判定为复杂且本身是长任务时，才额外推荐先做计划（避免把短计算也推去 plan_task）
        if rule.get("complex_boost") and complexity == "complex" and len(q) >= 30:
            score += float(rule["complex_boost"])
        if score >= 3.0:
            out.append((score, rule))
    out.sort(key=lambda x: -x[0])
    return out[:3]


def order_tools(tool_names: list[str], recommended: Iterable[str]) -> list[str]:
    """只做排序不删减：把推荐工具放到工具定义最前面，其余保持原顺序。"""
    names = list(tool_names)
    front = [t for t in recommended if t in names]
    seen: set[str] = set()
    ordered: list[str] = []
    for t in front:
        if t not in seen:
            seen.add(t)
            ordered.append(t)
    ordered += [t for t in names if t not in seen]
    return ordered


# ---------------------------------------------------------------------------
# 拼装预选块
# ---------------------------------------------------------------------------


def build_block(
    *,
    query: str,
    tasks: list[tuple[float, dict[str, Any]]],
    matched: list[SkillEntry],
    tool_names: list[str],
    saver: bool = False,
) -> str:
    """只给方向：一行方向 + 优先工具 + 可参考技能名，不直接灌技能全文与长说明。"""
    tool_set = set(tool_names)
    parts: list[str] = []

    top_tasks = tasks[:2]
    labels = [rule["label"] for _, rule in top_tasks]
    if labels:
        parts.append("；".join(labels))

    front: list[str] = []
    for _, rule in top_tasks:
        for t in rule.get("tools", ()):
            if t in tool_set and t not in front:
                front.append(t)
    for e in matched:
        if e.kind == "code" and e.tool_name in tool_set and e.tool_name not in front:
            front.append(e.tool_name)
    if front:
        parts.append("优先工具：" + "、".join(front[:4]))

    names = [e.name for e in matched[: (1 if saver else 2)]]
    if names:
        suffix = "（需要做法时用 load_skill）" if "load_skill" in tool_set else ""
        parts.append("可参考技能：" + "、".join(names) + suffix)

    if not parts:
        return ""
    return "【本轮方向】" + "；".join(parts)


async def select_for_turn(
    db,
    query: str,
    tool_names: list[str],
    *,
    saver: bool = False,
) -> tuple[dict[str, Any], str]:
    """为这一轮给出方向提示，返回 (摘要, 注入系统提示的一行方向文本)。"""
    query = (query or "").strip()
    if not query:
        return {}, ""
    try:
        entries = await load_entries(db)
    except Exception:  # noqa: BLE001 —— 选择失败不影响正常对话
        entries = []
    if not entries:
        return {}, ""

    complexity = ""
    try:
        from app.core import governance

        complexity = str((governance.analyze_complexity(query) or {}).get("level") or "")
    except Exception:  # noqa: BLE001
        complexity = ""

    tasks = match_tasks(query, complexity=complexity)
    matched_pairs = match_skills(query, entries, saver=saver)
    matched = [e for _, e in matched_pairs]

    tool_set = set(tool_names)
    recommended: list[str] = []
    for _, rule in tasks[:2]:
        for t in rule.get("tools", ()):
            if t in tool_set and t not in recommended:
                recommended.append(t)
    for e in matched:
        if e.kind == "code" and e.tool_name in tool_set and e.tool_name not in recommended:
            recommended.append(e.tool_name)
    recommended = recommended[:6]

    if not tasks and not matched:
        return {}, ""

    block = build_block(
        query=query,
        tasks=tasks,
        matched=matched,
        tool_names=tool_names,
        saver=saver,
    )
    if not block:
        return {}, ""
    meta: dict[str, Any] = {
        "tasks": [{"id": rule["id"], "label": rule["label"]} for _, rule in tasks[:2]],
        "skills": [
            {"slug": e.slug, "name": e.name, "kind": e.kind, "use": e.use} for e in matched[:2]
        ],
        "tools": recommended,
    }
    return meta, block


# ---------------------------------------------------------------------------
# 用户在输入框主动选择的技能 / 工具 / 快捷控制
# ---------------------------------------------------------------------------

# 与前端「+」面板里的「对话控制」一一对应；id 会随请求 chat.quick 传上来
QUICK_ITEMS: dict[str, dict[str, Any]] = {
    "kb": {
        "label": "先查本地知识库",
        "hint": "优先用 kb_search 检索并用 [编号] 标注出处；知识库里没有就如实说明，不要把通用知识说成出自知识库。",
        "tools": ("kb_search",),
    },
    "web": {
        "label": "先联网搜索",
        "hint": "先用 web_search / http_request 查证再回答，并在回复里附上来源链接；查不到就如实说明没查到。",
        "tools": ("web_search", "http_request"),
    },
    "saver": {
        "label": "省 token 模式",
        "hint": "历史上下文按精简策略处理，回答更紧凑，少客套与重复。",
        "tools": (),
    },
}

_MAX_PICKED_PROMPT_CHARS = 3200
_MAX_PICKED_TOTAL_CHARS = 9000


def _match_entry(ref: str, entries: list[SkillEntry]) -> SkillEntry | None:
    """按 slug / 名称精确匹配（忽略大小写），匹配不到时退而做包含匹配。"""
    ref = (ref or "").strip().lower()
    if not ref:
        return None
    for e in entries:
        if e.slug.lower() == ref or e.name.lower() == ref:
            return e
    for e in entries:
        if ref in (e.slug.lower(), e.name.lower()) or e.name.lower() in ref:
            return e
    return None


async def resolve_user_picks(
    db,
    *,
    skills: Iterable[str] = (),
    tools: Iterable[str] = (),
    quick: Iterable[str] = (),
    blocked_check: Callable[[str], Awaitable[bool]] | None = None,
) -> tuple[dict[str, Any], str, list[str], set[str]]:
    """解析输入框里主动选择的技能 / 工具 / 快捷控制。

    返回 (摘要 meta, 注入系统提示的文本块, 本轮强制可用的工具, 快捷标记集合)。
    工具是否真正可用由 `blocked_check` 判定（例如 shell_exec 需要全局开关），被阻断的直接忽略。
    """
    from app.tools.base import get_spec  # 延迟导入，避免循环依赖

    flags: set[str] = set()
    for q in quick or ():
        qid = str(q or "").strip().lower()
        if qid in QUICK_ITEMS:
            flags.add(qid)

    forced: list[str] = []
    meta: dict[str, Any] = {"skills": [], "tools": [], "quick": []}
    lines: list[str] = []
    prompt_sections: list[str] = []

    # 1) 技能：提示词技能直接注入完整做法；代码技能把它的工具强制带上
    refs = [str(x).strip() for x in skills or () if str(x).strip()]
    entries: list[SkillEntry] = []
    if refs:
        try:
            entries = await load_entries(db)
        except Exception:  # noqa: BLE001
            entries = []
    seen_slug: set[str] = set()
    total_chars = 0
    for ref in refs[:6]:
        e = _match_entry(ref, entries)
        if e is None or e.slug in seen_slug:
            continue
        seen_slug.add(e.slug)
        meta["skills"].append({"slug": e.slug, "name": e.name, "kind": e.kind, "use": e.use, "id": e.slug})
        if e.kind == "code":
            tn = e.tool_name
            if get_spec(tn) is not None and tn not in forced:
                forced.append(tn)
                lines.append(f"· 指定代码技能：{e.name} → 本轮直接调用工具 {tn}（{e.use}）")
        else:
            prompt = (e.prompt or "").strip()
            if not prompt:
                continue
            if len(prompt) > _MAX_PICKED_PROMPT_CHARS:
                prompt = prompt[:_MAX_PICKED_PROMPT_CHARS].rstrip() + "\n…（技能较长已节选）"
            room = _MAX_PICKED_TOTAL_CHARS - total_chars
            if room <= 200:
                continue
            if len(prompt) > room:
                prompt = prompt[:room].rstrip() + "\n…（后续内容略）"
            total_chars += len(prompt)
            prompt_sections.append(f"【按用户指定技能执行：{e.name}】\n适用：{e.use}\n{prompt}")

    # 2) 工具：校验存在且未被系统阻断；强制加入本轮可用工具
    for ref in [str(x).strip() for x in tools or () if str(x).strip()][:8]:
        spec = get_spec(ref)
        if spec is None:
            continue
        if blocked_check is not None and await blocked_check(ref):
            continue
        if ref not in forced:
            forced.append(ref)
        if not any(t["name"] == ref for t in meta["tools"]):
            meta["tools"].append({"name": ref, "label": spec.display_name or ref, "id": ref})

    # 3) 快捷控制：按固定顺序输出，附带需要的工具
    for qid in [k for k in QUICK_ITEMS if k in flags]:
        item = QUICK_ITEMS[qid]
        meta["quick"].append({"id": qid, "label": item["label"]})
        for t in item.get("tools", ()):
            if get_spec(t) is None:
                continue
            if blocked_check is not None and await blocked_check(t):
                continue
            if t not in forced:
                forced.append(t)

    if not (meta["skills"] or meta["tools"] or meta["quick"]):
        return {}, "", [], set()

    block_lines = ["【用户主动选择】（用户在输入框左侧面板里亲自指定了本轮配置，请照此执行；不用向用户复述这段说明）"]
    if meta["skills"]:
        block_lines.append(
            "· 指定技能："
            + "、".join(f"{s['name']}（{'代码技能' if s['kind'] == 'code' else '提示词技能'}）" for s in meta["skills"])
        )
    if meta["tools"]:
        block_lines.append(
            "· 指定工具：" + "、".join(f"{t['label']}（{t['name']}）" for t in meta["tools"]) + " → 本轮优先使用这些工具"
        )
    for qid in [k for k in QUICK_ITEMS if k in flags]:
        block_lines.append(f"· {QUICK_ITEMS[qid]['label']}：{QUICK_ITEMS[qid]['hint']}")
    if prompt_sections:
        block_lines.append("（提示词技能做法见下方对应段落，不需要再调用 load_skill）")

    block = "\n".join(block_lines)
    if prompt_sections:
        block += "\n\n" + "\n\n".join(prompt_sections)
    return meta, block, forced, flags
