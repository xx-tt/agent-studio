from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from pydantic import BaseModel


@dataclass
class ToolSpec:
    """一个可被 Agent 调用的工具。"""

    name: str
    display_name: str
    description: str  # 给模型看的说明：能做什么、参数、何时用
    category: str  # files / search / compute / net / dev / agent
    args_model: type[BaseModel]
    handler: Callable[[Any], Awaitable[str]]
    default_enabled: bool = True
    danger: bool = False  # 前端标注（代码执行 / 写入 / 外部请求）
    confirm: bool = False  # 是否每次执行前都需要用户确认（如 shell_exec）
    interactive: bool = False  # 是否可能在执行中弹出确认卡片


_REGISTRY: dict[str, ToolSpec] = {}


def register(spec: ToolSpec) -> ToolSpec:
    if spec.name in _REGISTRY:
        raise ValueError(f"duplicate tool: {spec.name}")
    spec.interactive = spec.interactive or spec.confirm or spec.name in WRITE_TOOLS
    _REGISTRY[spec.name] = spec
    return spec


def get_spec(name: str) -> ToolSpec | None:
    return _REGISTRY.get(name)


def unregister(name: str) -> None:
    """移除一个动态注册的工具（例如技能库里的代码技能被关闭或删除）。"""
    _REGISTRY.pop(name, None)


def all_specs() -> list[ToolSpec]:
    return list(_REGISTRY.values())


# 这些工具在执行过程中可能向用户弹出确认卡片
WRITE_TOOLS = {
    "fs_write",
    "fs_delete",
    "fs_move",
    "create_artifact",
    "plan_task",
    "browser_open",
    "browser_click",
    "browser_type",
    "browser_screenshot",
    "browser_extract",
    "desktop_input",
    "app_launch",
}

# 每个工具的「限制条件 + 失败时返回什么」——集中维护，和 description 一起交给模型。
# 模型靠这些信息决定何时调用、失败后重试还是换方案，所以必须写清 code 与边界。
TOOL_LIMITS: dict[str, str] = {
    "fs_list": "限制：只能列出授权目录（默认仅工作区）；条目超过 max_entries 时 truncated=true。失败：code=path_denied（越界或不存在）、not_a_dir。",
    "fs_read": "限制：只能读授权目录内的文件；文本按 start_line / max_lines 分页，单页最多 max_chars 字符，下一页起点见 data.next_start_line；xlsx/docx/pptx/pdf 自动抽取文字与表格。失败：code=path_denied、is_dir（应改用 fs_list）、binary、extract_failed、out_of_range。",
    "fs_search": "限制：跳过 .git / node_modules / .venv 等依赖目录与二进制、超大文件，单个文件最多返回 3 行命中；超过 max_results 条时 truncated=true。失败：code=path_denied、not_a_dir。",
    "fs_write": "限制：只写授权目录内的文本文件（UTF-8）；每次写入都会先弹批准卡片（新建为低风险、可在当前会话记住；覆盖与大文件必问），写前备份、可撤销。失败：code=path_denied、is_dir、exists（mode=create 且文件已存在）、approval_denied、io_error。",
    "fs_delete": "限制：不能删除工作区/授权目录本身；删除目录必须 recursive=true；删除前备份、可撤销。失败：code=path_denied、protected、need_recursive、approval_denied、io_error。",
    "fs_move": "限制：源必须存在、目标不能已存在、不能把目录移进它自己里面；需批准、可撤销。失败：code=path_denied、protected、exists、invalid_target、approval_denied、io_error。",
    "shell_exec": "限制：默认关闭——需先在「设置 → 命令执行」打开总开关并在「工具」页开启本工具；只能执行允许列表内的单条命令，禁止管道 / 重定向 / && / ; / 命令替换；危险命令直接拒绝（即使批准也不执行）；每次执行前弹批准卡片，命令与工作目录可修改后再批准；输出超上限截断并置 truncated=true。失败：code=disabled、danger_rejected、rejected、approval_denied、path_denied、timeout、interrupted、nonzero_exit、spawn_failed。",
    "browser_open": "限制：只支持 http/https，禁止文件下载；访问新域名先弹批准卡片（同一会话内同一域名只问一次）；返回正文为预览（约 2000 字），完整内容用 browser_extract 分页读取。失败：code=invalid_url、approval_denied、browser_unavailable（无法启动无头浏览器）、browser_error。",
    "browser_click": "限制：必须先用 browser_open 打开页面；selector 与 text 二选一。失败：code=invalid_args、not_found（元素不存在）、approval_denied、browser_unavailable、browser_error。",
    "browser_type": "限制：必须先用 browser_open 打开页面；selector 必须指向输入框 / 文本域。失败：code=not_found、browser_unavailable、browser_error。",
    "browser_screenshot": "限制：保存路径须在授权目录内且以 .png / .jpg 结尾；写入前弹批准卡片（新建低风险可记住，覆盖必问）；可预览、可撤销。失败：code=approval_denied、invalid_args、is_dir、path_denied、browser_unavailable、browser_error。",
    "browser_extract": "限制：必须先用 browser_open 打开页面；按行分页（start_line / max_lines / max_chars），truncated=true 时下一页起点见 data.next_start_line。失败：code=not_found、browser_unavailable、browser_error。",
    "create_artifact": "限制：只能写到授权目录内；生成前弹批准卡片（覆盖已有文件必问，新建低风险可在当前会话记住）；可预览、可撤销。失败：code=path_denied、is_dir、approval_denied、generate_failed（内容结构不符合 kind 要求时按 error 调整 spec 重试）。",
    "remember": "限制：只保存跨会话仍然有用的长期信息，一次性内容不要存；相同内容会合并更新。失败：code=invalid_args。",
    "recall": "没有匹配时返回 ok=true 且 data.count=0，不是错误。",
    "task_memory": "失败：code=path_denied（artifact 路径越界）、invalid_args。",
    "plan_task": "限制：步骤 1-15 个（建议 3-8 个）；每个步骤可以是一句话，也可以是 {text, tool}（tool 填这一步计划使用的工具名，必须是当前已开启的工具）；用户拒绝后不会执行。失败：code=plan_rejected、invalid_tool（工具不存在）。",
    "update_plan": "限制：step_index 从 1 开始且必须在当前计划范围内；revise 会替换当前步骤之后的全部步骤（不要重复已完成步骤），revise 里的步骤同样支持 {text, tool}。失败：code=no_plan、invalid_step、invalid_tool。",
    "kb_search": "限制：只能检索用户已加入本地知识库的文档；混合检索（BM25 关键词 + 向量语义，RRF 融合），未配置向量模型时自动退化为纯关键词检索（data.retrieval 里标注本次模式）；top_k 范围 1-10；没有命中时返回 ok=true 且 data.count=0。",
    "calculator": "限制：只支持上述数学函数与常量，不接受变量、赋值或代码；表达式最长 200 字符。失败：code=invalid_expression、divide_by_zero、too_long。",
    "web_search": "限制：依赖公网搜索页面解析，可能因网络或反爬失败；最多返回 10 条，摘要不足时再用 http_request 打开链接。失败：code=search_failed。",
    "http_request": "限制：只允许公网 http/https（内网/本机地址直接拒绝）；重定向超过 4 次报错；正文最长 max_chars（默认 4000）；首次访问某个域名先弹批准卡片（同一会话内同域名只问一次）。失败：code=approval_denied、invalid_url、timeout、request_failed、too_many_redirects。",
    "python_exec": "限制：默认超时 20 秒；执行不弹确认卡片但全部写审计；适合一次性计算、批处理与验证，不要用它反复探测或编辑已有 Word/PDF 文档结构（改已有 Word 请用 docx_edit，生成新交付物请用 create_artifact）；stdout 超 6000 字符截断并置 truncated=true。失败：code=python_unavailable、timeout、runtime_error（exit_code 非 0，stderr 里有回溯）、spawn_failed。",
    "docx_edit": "限制：只处理工作区内的 .docx，按 operations 一次完成所有增改，自动跳过与原文重复的新段落；默认另存为「原文件名-已修改.docx」，目标已存在时自动递增 -v2/-v3 新版本，不覆盖上一版（显式指定 output=path 才覆盖并先备份）；操作失败时返回 edit_failed 及具体找不到哪个段落/表格，请按提示调整 find 一次重试，不要改用 python_exec 反复试错。失败：code=path_denied、invalid_args、edit_failed。",
    "desktop_screenshot": "限制：仅 Windows；截屏保存到工作区 .agent/screenshots/，首次保存会弹批准卡片（低风险、可在会话内记住）；有视觉模型配置时自动返回画面描述，没有时用 desktop_ui_tree 文本感知。失败：code=deps_missing（未安装依赖）、no_session、screen_unavailable、approval_denied。",
    "desktop_ui_tree": "限制：仅 Windows；app 参数填窗口标题或进程名关键字，留空返回窗口清单；最多 300 个元素，超出按广度优先截断；自绘界面（游戏/远程桌面）可能读不到元素（code=tree_empty），改用截屏+坐标。返回的 ref 只在对应 tree_id 下有效，过期需重新读取。失败：code=deps_missing、window_not_found、tree_empty、no_session。",
    "desktop_input": "限制：仅 Windows；每次执行前弹批准卡片（高风险，不提供记住）；点击优先用 desktop_ui_tree 的 ref 定位（需带对应 tree_id），坐标一律 0-1000 归一化（主屏）；type 支持中文（剪贴板粘贴，输入后恢复原剪贴板），带 ref/x/y 时先点击再输入、不带位置时在当前焦点输入；key（如 enter / tab）无需位置，只接受 pyautogui 键名（组合键用 + 连接）；scroll 需要位置；鼠标甩到屏幕左上角会触发紧急制动中止。失败：code=invalid_args、approval_denied、action_failed、deps_missing、no_session。",
    "desktop_window": "限制：仅 Windows；list 只读免审批，激活/最小化/最大化弹低风险卡片（可会话内记住），close 弹高风险卡片；按窗口标题或进程名关键字定位。失败：code=window_not_found、window_failed、deps_missing、no_session。",
    "pii_scan": "限制：只读扫描文本或工作区内的单个文件（txt/md/csv/json/docx/xlsx，上限 2MB），识别身份证、手机号、邮箱、银行卡号与密钥/口令；返回命中类型、数量与脱敏预览，不输出原文。失败：code=invalid_args、read_failed。",
    "risk_assess": "限制：只做预评估，不执行目标工具；返回系统级硬拦截（越界路径、内网地址、危险命令）或是否需要用户确认（危险操作、外发数据、个人信息）。失败：code=invalid_args。",
    "load_skill": "限制：只读取已启用技能的文本做法或参数说明，不执行代码、不修改技能；提示词最多返回 4000 字符。匹配到多个候选时返回 candidates 列表，请用 slug 精确再查。失败：code=not_found（无匹配，data.available 列出可用技能）、io_error。",
    "vision_emotion": "限制：本地离线推理，不联网、不外发；只识别人脸表情（7 类），图片需在工作区或已授权目录内且 ≤20MB（png/jpg/jpeg/bmp/webp），最多 8 张人脸；confidence 为模型置信度（测试集准确率约 69%，悲伤易与中性混淆），结论仅供参考；没检测到人脸时 ok=true 且 data.count=0。失败：code=path_denied、invalid_args、deps_missing、no_model、model_error。",
    "app_launch": "限制：仅 Windows；target 仅支持常用别名（notepad / calc / explorer / msedge / chrome / firefox / mspaint）或可执行文件绝对路径；url 仅支持 http/https 且仅用于浏览器；白名单别名（未带 args）直接启动（risk=low，可在当前会话记住）；非别名（绝对路径 / PATH 名）或带 args 启动需逐次确认（risk=high，不记住，卡片给出完整命令行）；命令行宿主（cmd / powershell / pwsh / wscript / cscript / mshta / regsvr32 / rundll32 / bash / sh / wsl / python / pythonw / node）被拒，须改用 shell_exec；会真实启动桌面进程并等待窗口就绪（默认 15 秒，最多 30 秒），窗口就绪后尝试把它带到前台（data.focused；未成功时后续键鼠操作前先用 desktop_window activate 聚焦）；浏览器带 url 时标题一直未命中会再按「启动后新出现且同进程名的窗口」确认（data.matched_by=title/process），不负责关闭窗口/进程；写审计。失败：code=deps_missing（非 Windows 或缺 pywinauto/pyautogui）、no_session、invalid_args（含命令行宿主）、app_not_found、approval_denied、launch_failed、window_timeout。",
    "task_verify": "限制：只读验证（不写文件、不动键鼠、不弹审批）；仅 Windows（none 判据除外，缺 pywinauto/pyautogui 时 desktop 判据返回 deps_missing）；value 对 window_title_contains / ui_contains / url_contains 必填，匹配忽略大小写与首尾空白，空值直接不通过；window 用于 window_title_contains / ui_contains / url_contains 限定窗口（标题或进程名关键字）；timeout 0–10 秒，0=只测一次，>0 时每 0.4 秒轮询到通过或超时；screenshot_changed 的 baseline 传工作区相对路径（如 .agent/screenshots/desktop-xxx.png）或已存在的绝对 png 路径，差异像素占比 ≥1% 判为变化，不给 baseline 时在 timeout 内比较相邻两次采样（timeout=0 也会采两次），基线不存在/读取失败直接不通过；ui_contains 同时匹配元素名称与 Value（输入框文本），先比名称、再比 Value，observed.matched_field 标明命中字段；ui_contains 找不到窗口返回「窗口未找到」；每次调用写审计。失败：code=verify_failed（验证未通过，data.verified=false 且 data.reason / data.observed 给出观测）、no_session、deps_missing（data.install 给安装命令）。",
    # 悬浮应用助手专用工具（不在普通工具页暴露开关），同样给出边界与失败码
    "setup_status": "限制：只读汇总模型、向量/视觉、知识库、工具开关、MCP 与一键场景状态；不修改任何配置。失败：code=setup_error。",
    "setup_apply_scenario": "限制：key 仅支持 document_qa / desktop / dev / mcp；先弹审批卡片，用户批准后才会创建模型、开工具或装 MCP；不接受 API Key。失败：code=approval_denied、invalid_scenario、setup_failed。",
    "setup_model": "限制：kind 仅支持 embedding / vision；只借用已有主模型 API Key 自动创建同类模型并测试连通，不接受明文 Key，不覆盖现有默认模型。失败：code=approval_denied、no_main_key、model_test_failed。",
    "setup_tool": "限制：name 必须是已注册的内置工具名；开启 shell_exec 会同步打开「设置 → 命令执行」总开关；关闭工具后模型立即看不到该工具。失败：code=unknown_tool、approval_denied。",
    "setup_mcp": "限制：template 仅支持 filesystem / fetch / git / sqlite / sequential_thinking；filesystem / git 需 dir，sqlite 需 db，缺少时先向用户询问；创建后会自动测试连接并同步工具。失败：code=approval_denied、mcp_connect_failed、invalid_args。",
    "setup_kb_build": "限制：action 仅支持 status / import / rebuild / search / guide；import 只能读授权工作区内的文件（需用户批准）；rebuild 在未配向量模型时自动借用主模型 Key 创建并全量重建索引（需批准）。失败：code=approval_denied、path_denied、missing_arg、model_test_failed、invalid_action。",
    "setup_guide": "限制：只读回答固定主题说明，topic 仅支持 start / kb / desktop / mcp / shell / approval / privacy。失败：code=unknown_topic。",
    "setup_navigate": "限制：只读定位并高亮前端界面，不修改数据；仅用于回答「在哪 / 带我去」。失败：code=route_not_found、invalid_args。",
    "setup_list_items": "限制：只读盘点，what 仅支持 models / skills / workflows / documents / tools / mcp；返回已存在对象的简要清单。失败：code=invalid_args。",
    "setup_switch_model": "限制：只能把已有模型设为默认，按名称/模型 ID/模型名模糊匹配；不创建模型、不接受 API Key；匹配不唯一时列出候选请用户确认。失败：code=not_found、ambiguous、approval_denied。",
    "setup_skill": "限制：action 支持 create / list / update / toggle；code 技能需定义 run(args)，禁止子进程、删文件与外连；prompt 技能不会被聊天自动触发，需在工作流步骤引用或由 AI 构建工作流选用。失败：code=approval_denied、invalid_args、skill_error。",
    "setup_workflow": "限制：action 支持 create / list / update；步骤 3-6 个为宜，支持 {参数} 与 {参数=默认值} 模板；创建后需批准。失败：code=approval_denied、invalid_args。",
}

RETURN_CONTRACT = (
    "返回：统一 JSON 信封 {ok, summary, data, truncated, error, code}；"
    "失败时 ok=false，按 error 与 code 决定重试、换参数或换方案，不要当成成功，也不会返回裸异常堆栈。"
)


def full_description(spec: ToolSpec) -> str:
    """工具 description 的完整版：能做什么 + 参数（在 args schema 里）+ 限制与失败 code + 返回格式。"""
    parts = [(spec.description or "").strip()]
    limits = TOOL_LIMITS.get(spec.name, "")
    if limits:
        parts.append(limits)
    parts.append(RETURN_CONTRACT)
    return "\n".join(p for p in parts if p)


def spec_out(spec: ToolSpec, enabled: bool, *, blocked_reason: str | None = None) -> dict:
    return {
        "name": spec.name,
        "display_name": spec.display_name,
        "description": spec.description,
        "full_description": full_description(spec),
        "category": spec.category,
        "enabled": enabled,
        "default_enabled": spec.default_enabled,
        "available": blocked_reason is None,
        "blocked_reason": blocked_reason or "",
        "danger": spec.danger,
        "confirm": spec.confirm,
        "interactive": spec.interactive,
        "args_schema": spec.args_model.model_json_schema(),
    }
