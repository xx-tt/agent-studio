import { createRouter, createWebHistory } from 'vue-router'
import ChatView from './views/ChatView.vue'
import WorkspaceView from './views/WorkspaceView.vue'
import KnowledgeView from './views/KnowledgeView.vue'
import WorkflowsView from './views/WorkflowsView.vue'
import SkillsView from './views/SkillsView.vue'
import ToolsView from './views/ToolsView.vue'
import AuditView from './views/AuditView.vue'
import SettingsView from './views/SettingsView.vue'

const routes = [
  { path: '/', redirect: '/chat' },
  { path: '/chat', component: ChatView },
  { path: '/workspace', component: WorkspaceView },
  { path: '/knowledge', component: KnowledgeView },
  { path: '/workflows', component: WorkflowsView },
  { path: '/skills', component: SkillsView },
  { path: '/canvas', redirect: (to) => ({ path: '/workflows', query: { ...to.query, view: 'canvas' } }) },
  { path: '/tools', component: ToolsView },
  { path: '/audit', component: AuditView },
  { path: '/settings', component: SettingsView }
]

export default createRouter({
  history: createWebHistory(),
  routes
})
