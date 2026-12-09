import api from './client'
import type { Plugin, FormField, PluginAction } from './types'

export const PAGE_BASE = '/app/movie-ext/mp/api/v1/'

export interface PluginStatistic {
  total: number
  enabled: number
  disabled: number
  builtin: number
}

export interface RuntimeCapabilities {
  contract: string
  hooks: string[]
  implemented_hooks: string[]
  module_federation: boolean
  page_host: boolean
  install_from_remote: boolean
  uninstall_user_plugin: boolean
  invoke_plugin_action: boolean
}

export interface PluginSavePayload {
  enabled?: boolean
  config?: Record<string, any>
}

export interface PluginInstallPayload {
  url?: string
  path?: string
}

export function pluginPageUrl(pluginId: string): string {
  return `${PAGE_BASE}plugin/page/${encodeURIComponent(pluginId)}`
}

export const pluginApi = {
  list: (refresh = false) => api.get<Plugin[]>('plugin/', { refresh }),
  statistic: () => api.get<PluginStatistic>('plugin/statistic'),
  detail: (id: string) => api.get<Plugin>(`plugin/${id}`),
  form: (id: string) => api.get<FormField[]>(`plugin/form/${id}`),
  readme: (id: string) => api.get<string>(`plugin/readme/${id}`),
  save: (id: string, payload: PluginSavePayload) => api.post(`plugin/${id}`, payload),
  install: (id: string, payload: PluginInstallPayload = {}) => api.post(`plugin/install/${id}`, payload),
  reset: (id: string) => api.post(`plugin/reset/${id}`, {}),
  remove: (id: string) => api.delete(`plugin/${id}`),
  execute: (id: string, actionId: string, payload: Record<string, any> = {}) =>
    api.post(`plugin/execute/${id}/${actionId}`, payload),
  actions: () => api.get<PluginAction[]>('plugin/actions'),
  capabilities: () => api.get<RuntimeCapabilities>('plugin/runtime/capabilities'),
}

export default pluginApi
