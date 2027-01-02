/**
 * 工具 / 产物 → 图标名映射（对话里的工具卡片、任务抽屉、工具页共用一份）
 * 图标本体在 components/AppIcon.vue 里手绘。
 */
export const TOOL_ICONS = {
  fs_list: 'folder',
  fs_read: 'file',
  fs_write: 'edit',
  fs_delete: 'trash',
  fs_move: 'move',
  fs_search: 'search',
  shell_exec: 'terminal',
  python_exec: 'code',
  calculator: 'calc',
  web_search: 'search',
  http_request: 'http',
  browser_open: 'browserOpen',
  browser_click: 'browserClick',
  browser_type: 'browserType',
  browser_screenshot: 'image',
  browser_extract: 'browserExtract',
  create_artifact: 'artifact',
  docx_edit: 'edit',
  plan_task: 'plan',
  update_plan: 'plan',
  remember: 'brain',
  recall: 'brain',
  task_memory: 'brain',
  load_skill: 'brain',
  kb_search: 'knowledge',
  desktop_screenshot: 'desktop',
  desktop_ui_tree: 'uiTree',
  desktop_input: 'mouse',
  desktop_window: 'appWindow',
  app_launch: 'play',
  task_verify: 'check',
  vision_emotion: 'eye'
}

export const ARTIFACT_ICONS = {
  pptx: 'pptx',
  docx: 'docx',
  xlsx: 'xlsx',
  pdf: 'pdf',
  image: 'image',
  png: 'image',
  jpg: 'image',
  jpeg: 'image'
}

export function toolIcon(name) {
  return TOOL_ICONS[name] || 'tools'
}

export function artifactIcon(kind) {
  return ARTIFACT_ICONS[kind] || 'file'
}
