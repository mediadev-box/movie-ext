import { createRouter, createWebHashHistory } from 'vue-router'

// 用 hash 路由：产物被挂在网关子路径下，hash 最省心，无需后端 rewrite。
const routes = [
  { path: '/', redirect: '/plugin' },
  { path: '/plugin', name: 'plugin', component: () => import('@/views/PluginView.vue') },
  { path: '/workflow', name: 'workflow', component: () => import('@/views/WorkflowView.vue') },
  { path: '/:pathMatch(.*)*', redirect: '/plugin' },
]

export default createRouter({ history: createWebHashHistory(), routes })
