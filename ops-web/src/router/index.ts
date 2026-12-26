import { createRouter, createWebHashHistory, type RouteRecordRaw } from 'vue-router'
import { readToken } from '@/api/client'

const routes: RouteRecordRaw[] = [
  {
    path: '/login',
    name: 'login',
    component: () => import('@/views/LoginView.vue'),
    meta: { title: '运营登录', public: true },
  },
  { path: '/', redirect: '/tenants' },
  {
    path: '/tenants',
    name: 'tenants',
    component: () => import('@/views/TenantsView.vue'),
    meta: { title: '租户总览' },
  },
  { path: '/fde', redirect: '/fde/projects' },
  {
    path: '/fde/projects',
    name: 'fde-projects',
    component: () => import('@/views/fde/ProjectsView.vue'),
    meta: { title: '实施台账' },
  },
  {
    // 放在 :id 之前：否则 /fde/projects/new 会被当成一个项目 id
    path: '/fde/projects/new',
    name: 'fde-new',
    component: () => import('@/views/fde/NewProjectView.vue'),
    meta: { title: '新建实施项目' },
  },
  {
    path: '/fde/projects/:id',
    name: 'fde-project',
    component: () => import('@/views/fde/ProjectDetailView.vue'),
    meta: { title: '实施项目' },
  },
  {
    path: '/fde/acceptance',
    name: 'fde-acceptance',
    component: () => import('@/views/fde/AcceptanceView.vue'),
    meta: { title: '验收看板' },
  },
  { path: '/:pathMatch(.*)*', redirect: '/tenants' },
]

const router = createRouter({ history: createWebHashHistory(), routes })

router.beforeEach((to) => {
  const token = readToken()
  if (!token && !to.meta.public) return { name: 'login', query: { next: to.fullPath } }
  if (token && to.name === 'login') return { name: 'tenants' }
  return true
})

export default router
