import api from './client'
import type { Workflow, ActionMeta, SchedulerStatus } from './types'

export interface WorkflowTimerRunResult {
  ok: boolean
  workflow_id: string
  state: string
  result: string
}

export const workflowApi = {
  list: () => api.get<Workflow[]>('workflow/'),
  detail: (id: string) => api.get<Workflow>(`workflow/${id}`),
  create: (payload: Partial<Workflow>) => api.post<Workflow>('workflow/', payload),
  update: (id: string, payload: Partial<Workflow>) => api.put<Workflow>(`workflow/${id}`, payload),
  remove: (id: string) => api.delete(`workflow/${id}`),
  run: (id: string, fromBegin = false) => api.post(`workflow/${id}/run`, { from_begin: fromBegin }),
  start: (id: string) => api.post(`workflow/${id}/start`, {}),
  pause: (id: string) => api.post(`workflow/${id}/pause`, {}),
  reset: (id: string) => api.post(`workflow/${id}/reset`, {}),
  actions: () => api.get<ActionMeta[]>('workflow/actions'),
  eventTypes: () => api.get<string[]>('workflow/event_types'),
  timerStatus: () => api.get<SchedulerStatus>('workflow/timer/status'),
  timerRun: (workflowId?: string) =>
    api.post<WorkflowTimerRunResult>('workflow/timer/run', workflowId ? { workflow_id: workflowId } : {}),
}

export default workflowApi
