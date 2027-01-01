// 技能的中文用途与调用场景标注（按 slug 匹配，仅作界面说明，不改变执行行为）
export const SKILL_HINTS = {
  gh_an_docx: {
    use: '创建、读取、修改 .docx，尽量保留原排版、字体与样式',
    when: '写简历/报告或要改已有 Word 文件时，在工作流步骤里引用'
  },
  gh_an_mcp_builder: {
    use: '按官方规范编写 MCP 服务与工具接口',
    when: '要接入外部服务、给 Agent 扩展新工具时'
  },
  gh_an_pdf: {
    use: '读取、提取文字、合并与生成 PDF',
    when: '需要解析 PDF 内容或导出 PDF 交付物时'
  },
  gh_an_pptx: {
    use: '创建、读取、编辑 .pptx 演示文稿',
    when: '要做汇报 PPT 或改已有幻灯片时'
  },
  gh_an_skill_creator: {
    use: '起草、改进、评测 SKILL.md 格式的技能',
    when: '要新建技能或优化现有技能做法时'
  },
  gh_an_webapp_testing: {
    use: '用 Playwright 自动点击、截图，验证本地网页交互',
    when: '前端改完想自动验证一遍、确认没坏时'
  },
  gh_an_xlsx: {
    use: '创建、读取、编辑 Excel 表格、公式与格式',
    when: '要做数据统计、汇总表或导出 xlsx 时'
  },
  gh_ao_api_and_interface_design: {
    use: '定义稳定的接口契约、参数规范与模块边界',
    when: '设计后端接口或拆分模块职责时'
  },
  gh_ao_code_review_and_quality: {
    use: '多维度检查代码质量，含「规范符合度 / 问题影响」双轴 diff 审查',
    when: '写完一段代码、准备提交或合并前'
  },
  gh_ao_debugging_and_error_recove: {
    use: '按步骤定位测试失败、构建报错的根因并恢复',
    when: '报错、测试挂了或构建失败时'
  },
  gh_ao_observability_and_instrume: {
    use: '补日志、指标与诊断信息，让运行过程可追踪',
    when: '需要排查线上行为或监控服务状态时'
  },
  gh_ao_spec_driven_development: {
    use: '动手前先写清需求、边界与验收标准',
    when: '需求复杂、怕直接开工做偏时'
  },
  gh_ar_archify_review: {
    use: '按价值、成本、影响判断某条问题值不值得修',
    when: '待办很多、要排修复优先级时'
  },
  gh_ar_simplify_codebase: {
    use: '去除冗余复杂度，在不改变行为的前提下精简代码',
    when: '代码越堆越乱、想做一次清理时'
  },
  gh_ar_test_value: {
    use: '识别跑得慢、易误报、重复的测试并给出改法',
    when: '测试耗时过长或经常不稳定时'
  },
  gh_cf_security_audit: {
    use: '多阶段审查代码与 API 的真实漏洞，兼顾输入校验与加固清单',
    when: '发布前或要专门做一次安全体检时'
  },
  gh_cv_caveman: {
    use: '省 token 的极简回答，保留全部技术事实、去掉客套',
    when: '想让回复更短、不要长篇铺垫时'
  },
  gh_cv_caveman_compress: {
    use: '把长文档或记忆压成紧凑格式，节省上下文',
    when: '项目说明/记忆文件太长需要压缩时'
  },
  gh_cv_verify_and_stop: {
    use: '对照验收条件确认完成后立即停止，不擅自扩范围',
    when: '任务已达标、怕 Agent 继续加戏时'
  },
  gh_mp_codebase_design: {
    use: '设计「深模块」：简单接口、丰富实现，降低耦合',
    when: '规划新模块或重构接口边界时'
  },
  gh_mp_diagnosing_bugs: {
    use: '按诊断循环排查难复现问题与性能退化',
    when: '普通调试解决不了的诡异 Bug 时'
  },
  gh_mp_domain_modeling: {
    use: '梳理项目术语与核心概念，统一命名与边界',
    when: '项目概念混乱、要统一模型词汇时'
  },
  gh_mp_grilling: {
    use: '对方案与决策反复追问直到达成共识（完整版，含先问清再动手与写决策记录）',
    when: '想法不清楚、要压力测试方案或重要选型留档时'
  },
  gh_mp_improve_codebase_architect: {
    use: '找出架构摩擦点并输出可视化改进报告',
    when: '维护久了结构变乱、想系统梳理时'
  },
  gh_mp_tdd: {
    use: '先写失败测试再实现的红-绿-重构循环，含最小复现与回归保护',
    when: '实现核心逻辑、希望有测试兜底时'
  },
  gh_ts_design_taste_frontend: {
    use: '补视觉审美判断与浏览器自检，检查间距对齐配色',
    when: '做完页面想检查视觉是否舒服时'
  },
  gh_ts_taste_copywriting: {
    use: '用平实语言写页面、提示与按钮文案',
    when: '写落地页、引导语或按钮文字时'
  },
  gh_ui_ui_ux_pro_max: {
    use: '194 条行业规则与 141 条 UX 指南，覆盖视觉辨识度、可访问性与响应式布局',
    when: '做界面设计、排版调整或修交互细节时'
  },
  docx_run_audit: {
    use: '只读体检 .docx 段落 run：整段加粗、字号/颜色/字体混用逐段列出',
    when: '改简历或报告等已有 Word 后自动调用，确认没有排版错乱'
  },
  kb_health_check: {
    use: '只读统计知识库文档数、分块、向量覆盖率、同名重复与异常片段',
    when: '上传或重建知识库后、排查检索不准时调用'
  },
  delivery_file_check: {
    use: '只读校验交付物文件头、Office 部件完整性与占位文本，支持多文件',
    when: '生成或修改 Word/PDF/表格/图片后、回复用户前自动调用'
  },
  sk061e75e6: {
    use: '改已有 Word 前核对锚点 run 结构，改后调用 skill_docx_run_audit 校验格式一致',
    when: '每次修改简历/报告等已有 .docx 时'
  },
  sk8f176199: {
    use: '交付物生成/修改后调用 skill_delivery_file_check 与回读校验格式与内容',
    when: '任何 Word/PDF/表格/图片等文件交付前'
  }
}

export function skillHint(slug) {
  return SKILL_HINTS[slug] || null
}
