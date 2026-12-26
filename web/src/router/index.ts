import { createRouter, createWebHashHistory, type RouteRecordRaw } from 'vue-router'
import { TOKEN_KEY } from '@/api/client'

export interface RouteMetaShape {
  title: string
  group: string
  public?: boolean
}

const routes: RouteRecordRaw[] = [
  {
    path: '/login',
    name: 'login',
    component: () => import('@/views/LoginView.vue'),
    meta: { title: '登录与开通', group: '账户', public: true } satisfies RouteMetaShape,
  },
  {
    path: '/',
    name: 'workspace',
    alias: ['/workspace'],
    component: () => import('@/views/WorkspaceView.vue'),
    meta: { title: '首页', group: '总览' } satisfies RouteMetaShape,
  },
  {
    path: '/tasks',
    name: 'tasks',
    component: () => import('@/views/TasksView.vue'),
    meta: { title: '任务', group: '任务' } satisfies RouteMetaShape,
  },
  {
    path: '/chat/:sessionId?',
    name: 'chat',
    component: () => import('@/views/ChatView.vue'),
    meta: { title: '任务详情', group: '任务' } satisfies RouteMetaShape,
  },
  {
    path: '/knowledge',
    name: 'knowledge',
    component: () => import('@/views/KnowledgeView.vue'),
    meta: { title: '知识库', group: '知识' } satisfies RouteMetaShape,
  },
  {
    path: '/knowledge/eval',
    name: 'knowledge-eval',
    component: () => import('@/views/KnowledgeEvalView.vue'),
    meta: { title: '检索评测', group: '知识' } satisfies RouteMetaShape,
  },
  {
    // 放在 /knowledge/eval 之后：静态段优先匹配，这里的 :id 只兜真正文档
    path: '/knowledge/:id',
    name: 'document',
    component: () => import('@/views/DocumentView.vue'),
    meta: { title: '文档详情', group: '知识' } satisfies RouteMetaShape,
  },
  {
    path: '/agents',
    name: 'agents',
    component: () => import('@/views/AgentsView.vue'),
    meta: { title: '智能体', group: '能力' } satisfies RouteMetaShape,
  },
  {
    path: '/skills',
    name: 'skills',
    component: () => import('@/views/SkillsView.vue'),
    meta: { title: '能力', group: '能力' } satisfies RouteMetaShape,
  },
  {
    path: '/approvals',
    name: 'approvals',
    component: () => import('@/views/ApprovalsView.vue'),
    meta: { title: '等你确认', group: '任务' } satisfies RouteMetaShape,
  },
  {
    path: '/workflows',
    name: 'workflows',
    component: () => import('@/views/WorkflowsView.vue'),
    meta: { title: '工作流', group: '工作流' } satisfies RouteMetaShape,
  },
  {
    path: '/workflows/design',
    name: 'workflow-design',
    component: () => import('@/views/WorkflowDesignView.vue'),
    meta: { title: '流程设计', group: '工作流' } satisfies RouteMetaShape,
  },
  {
    path: '/workflows/tasks',
    name: 'workflow-tasks',
    component: () => import('@/views/WorkflowTasksView.vue'),
    meta: { title: '流程待办', group: '工作流' } satisfies RouteMetaShape,
  },
  {
    path: '/schedules',
    name: 'schedules',
    component: () => import('@/views/SchedulesView.vue'),
    meta: { title: '定时执行', group: '工作流' } satisfies RouteMetaShape,
  },
  {
    path: '/observability',
    name: 'observability',
    component: () => import('@/views/ObservabilityView.vue'),
    meta: { title: '运行观测', group: '观测' } satisfies RouteMetaShape,
  },
  {
    path: '/observability/traces',
    name: 'observability-traces',
    component: () => import('@/views/TracesView.vue'),
    meta: { title: '链路追踪', group: '观测' } satisfies RouteMetaShape,
  },
  {
    path: '/usage',
    name: 'usage',
    component: () => import('@/views/UsageView.vue'),
    meta: { title: '用量与费用', group: '配置' } satisfies RouteMetaShape,
  },
  {
    path: '/usage/cost',
    name: 'cost',
    component: () => import('@/views/CostView.vue'),
    meta: { title: '成本与账单', group: '配置' } satisfies RouteMetaShape,
  },
  {
    path: '/audit',
    name: 'audit',
    component: () => import('@/views/AuditView.vue'),
    meta: { title: '操作记录', group: '配置' } satisfies RouteMetaShape,
  },
  {
    path: '/admin',
    name: 'admin',
    component: () => import('@/views/AdminView.vue'),
    meta: { title: '团队设置', group: '配置' } satisfies RouteMetaShape,
  },
  {
    path: '/admin/identity',
    name: 'admin-identity',
    component: () => import('@/views/IdentityAdminView.vue'),
    meta: { title: '组织与身份', group: '配置' } satisfies RouteMetaShape,
  },
  {
    path: '/developers',
    name: 'developers',
    component: () => import('@/views/DeveloperView.vue'),
    meta: { title: '开发者', group: '配置' } satisfies RouteMetaShape,
  },
  {
    path: '/data-sources',
    name: 'data-sources',
    component: () => import('@/views/DataSourcesView.vue'),
    meta: { title: '数据源', group: '知识' } satisfies RouteMetaShape,
  },
  {
    path: '/models',
    name: 'models',
    component: () => import('@/views/ModelAccessView.vue'),
    meta: { title: '模型接入', group: '配置' } satisfies RouteMetaShape,
  },
  {
    path: '/api-keys',
    name: 'api-keys',
    component: () => import('@/views/ApiKeysView.vue'),
    meta: { title: '接入密钥', group: '配置' } satisfies RouteMetaShape,
  },
  {
    path: '/diagnostics',
    name: 'diagnostics',
    component: () => import('@/views/DiagnosticsView.vue'),
    meta: { title: '连接诊断', group: '配置' } satisfies RouteMetaShape,
  },
  { path: '/:pathMatch(.*)*', redirect: '/' },
]

const router = createRouter({
  history: createWebHashHistory(),
  routes,
})

router.beforeEach((to) => {
  const token = localStorage.getItem(TOKEN_KEY)
  const isPublic = Boolean(to.meta.public)
  if (!token && !isPublic) return { name: 'login', query: { next: to.fullPath } }
  if (token && to.name === 'login') return { name: 'workspace' }
  return true
})

export default router
