export interface FormField {
  id: string
  title?: string
  type?: string
  default?: any
  placeholder?: string
  tooltip?: string
  required?: boolean
  options?: { title: string; value: any }[]
}

export interface Plugin {
  id: string
  plugin_name: string
  plugin_desc?: string
  plugin_icon?: string
  plugin_label?: string
  plugin_version?: string
  plugin_author?: string
  plugin_author_url?: string
  plugin_config_prefix?: string
  installed?: boolean
  state?: boolean
  has_page?: boolean
  has_update?: boolean
  is_local?: boolean
  repo_url?: string
  add_time?: string
  builtin?: boolean
  tier?: string
  contract?: string
  runtime_status?: string
  form?: FormField[]
  actions?: PluginAction[]
  config?: Record<string, any>
}

export interface PluginAction {
  plugin_id: string
  plugin_name?: string
  action_id: string
  name: string
  desc?: string
  params?: FormField[]
}

export interface WorkflowActionItem {
  id: string
  type: string
  name?: string
  params?: Record<string, any>
}

export interface WorkflowFlowItem {
  source: string
  target: string
  id?: string
}

export interface Workflow {
  id: string
  name: string
  description?: string
  trigger_type?: string
  event_type?: string
  timer?: string
  state?: string
  current_action?: string
  result?: string
  run_count?: number
  actions: WorkflowActionItem[]
  flows?: WorkflowFlowItem[]
  execution_state?: { nodes?: Record<string, any>; progress?: number }
  add_time?: string
  last_time?: string
  // 调度信息（后端 scheduler 计算，只读）
  scheduled?: boolean
  cron_valid?: boolean
  cron_error?: string
  next_fire?: string
  last_fire?: string
  last_finish?: string
  last_state?: string
  last_error?: string
  running?: boolean
  skipped?: string
}

export interface SchedulerWorkflowInfo {
  id: string
  name: string
  timer: string
  trigger_type: string
  state: string
  scheduled: boolean
  cron_valid: boolean
  cron_error: string
  next_fire: string
  last_fire: string
  last_finish: string
  last_state: string
  last_error: string
  running: boolean
  skipped: string
}

export interface SchedulerStatus {
  enabled: boolean
  started_at: string
  last_tick: string
  tick_seconds: number
  max_concurrent: number
  run_timeout: number
  active: string[]
  last_error: string
  now: string
  items: SchedulerWorkflowInfo[]
  note: string
}

export interface ActionMeta {
  id: string
  name: string
  type: string
  group?: string
  tier?: string
  desc?: string
  params?: FormField[]
}
