<template>
  <v-dialog :model-value="modelValue" max-width="880" scrollable @update:model-value="(v: any) => emit('update:modelValue', v)">
    <v-card color="surface" rounded="lg">
      <v-card-title class="dlg-title">
        <v-icon size="18" color="primary" class="mr-2">mdi-source-branch</v-icon>
        {{ isNew ? '新建工作流' : `编辑 · ${form.name}` }}
      </v-card-title>
      <v-divider class="opacity-10" />
      <v-card-text class="pt-4" style="max-height: 68vh">
        <v-row dense>
          <v-col cols="12" md="6">
            <v-text-field v-model="form.name" label="名称" density="compact" variant="outlined" hide-details />
          </v-col>
          <v-col cols="12" md="6">
            <v-select
              v-model="form.trigger_type"
              :items="[
                { title: '手动触发', value: 'manual' },
                { title: '定时触发', value: 'timer' },
                { title: '事件触发', value: 'event' },
              ]"
              item-title="title" item-value="value"
              label="触发方式" density="compact" variant="outlined" hide-details
            />
          </v-col>
          <v-col cols="12">
            <v-textarea v-model="form.description" label="描述" rows="2" auto-grow density="compact" variant="outlined" hide-details />
          </v-col>
          <v-col v-if="form.trigger_type === 'timer'" cols="12" md="6">
            <v-text-field
              v-model="form.timer" label="Cron 表达式（分 时 日 月 周）"
              placeholder="0 3 * * *" density="compact" variant="outlined" hide-details class="mono"
            />
            <div class="presets">
              <v-chip v-for="p in cronPresets" :key="p.cron" size="x-small" variant="tonal" @click="form.timer = p.cron">
                {{ p.label }}
              </v-chip>
            </div>
          </v-col>
          <v-col v-if="form.trigger_type === 'event'" cols="12" md="6">
            <v-select
              v-model="form.event_type" :items="eventTypes" label="事件类型"
              density="compact" variant="outlined" hide-details clearable
            />
          </v-col>
        </v-row>

        <div class="section-head">
          <span>动作节点</span>
          <v-spacer />
          <v-menu>
            <template #activator="{ props: menuProps }">
              <v-btn size="small" color="primary" variant="tonal" prepend-icon="mdi-plus" v-bind="menuProps">添加节点</v-btn>
            </template>
            <v-list density="compact" max-height="360" style="min-width: 280px">
              <template v-for="group in groupedActions" :key="group.name">
                <v-list-subheader>{{ group.name }}</v-list-subheader>
                <v-list-item v-for="act in group.items" :key="act.id" @click="addNode(act)">
                  <v-list-item-title>
                    {{ act.name }}
                    <v-chip size="x-small" variant="text" :color="tierColor(act.tier)">{{ act.tier }}</v-chip>
                  </v-list-item-title>
                  <v-list-item-subtitle>{{ act.desc }}</v-list-item-subtitle>
                </v-list-item>
              </template>
            </v-list>
          </v-menu>
        </div>

        <div v-if="!nodes.length" class="empty">还没有节点，点击「添加节点」开始编排</div>
        <div v-for="(node, idx) in nodes" :key="node.id" class="node-box">
          <div class="node-head">
            <v-icon size="14" color="primary">{{ 'mdi-circle-small' }}</v-icon>
            <span class="node-title">{{ node.name || node.type }}</span>
            <v-chip size="x-small" variant="text" class="mono">{{ node.type }}</v-chip>
            <v-spacer />
            <v-btn icon size="x-small" variant="text" :disabled="idx === 0" @click="move(idx, -1)">
              <v-icon size="16">mdi-arrow-up</v-icon>
            </v-btn>
            <v-btn icon size="x-small" variant="text" :disabled="idx === nodes.length - 1" @click="move(idx, 1)">
              <v-icon size="16">mdi-arrow-down</v-icon>
            </v-btn>
            <v-btn icon size="x-small" variant="text" color="error" @click="removeNode(idx)">
              <v-icon size="16">mdi-close</v-icon>
            </v-btn>
          </div>
          <div v-if="resolveFields(node).length" class="node-body">
            <DynamicForm v-model="node.params" :fields="resolveFields(node)" />
          </div>
          <div v-else class="node-body muted">该动作无需参数</div>
        </div>

        <v-alert v-if="error" type="error" variant="tonal" density="compact" class="mt-3">{{ error }}</v-alert>
      </v-card-text>
      <v-divider class="opacity-10" />
      <v-card-actions>
        <v-spacer />
        <v-btn variant="text" @click="emit('update:modelValue', false)">取消</v-btn>
        <v-btn color="primary" :loading="saving" @click="save">保存</v-btn>
      </v-card-actions>
    </v-card>
  </v-dialog>
</template>

<script lang="ts" setup>
import { computed, reactive, ref, watch } from 'vue'
import DynamicForm from './DynamicForm.vue'
import workflowApi from '../api/workflow'
import type { ActionMeta, FormField, Workflow } from '../api/types'

const props = defineProps<{
  modelValue: boolean
  workflow: Workflow | null
  actionsMeta: ActionMeta[]
  eventTypes: string[]
}>()
const emit = defineEmits<{ 'update:modelValue': [boolean]; saved: [] }>()

const cronPresets = [
  { label: '每小时', cron: '0 * * * *' },
  { label: '每天 3:00', cron: '0 3 * * *' },
  { label: '每周一 9:00', cron: '0 9 * * 1' },
  { label: '每 30 分钟', cron: '*/30 * * * *' },
]

const form = reactive<any>({
  name: '',
  description: '',
  trigger_type: 'manual',
  event_type: '',
  timer: '',
})
const nodes = ref<any[]>([])
const saving = ref(false)
const error = ref('')

const isNew = computed(() => !props.workflow?.id)

const groupedActions = computed(() => {
  const map: Record<string, ActionMeta[]> = {}
  for (const act of props.actionsMeta || []) {
    const g = act.group || '其它'
    ;(map[g] = map[g] || []).push(act)
  }
  return Object.entries(map).map(([name, items]) => ({ name, items }))
})

function tierColor(tier?: string) {
  if (tier === 'p0') return 'success'
  if (tier === 'p1') return 'info'
  return 'secondary'
}

function resolveFields(node: any): FormField[] {
  if (Array.isArray(node.params_schema) && node.params_schema.length) return node.params_schema
  const meta = (props.actionsMeta || []).find((a) => a.type === node.type || a.id === node.type)
  return (meta?.params || []) as FormField[]
}

watch(
  () => props.modelValue,
  (open) => {
    if (!open) return
    error.value = ''
    const wf: any = props.workflow || {}
    form.name = wf.name || ''
    form.description = wf.description || ''
    form.trigger_type = wf.trigger_type || 'manual'
    form.event_type = wf.event_type || ''
    form.timer = wf.timer || ''
    nodes.value = (wf.actions || []).map((n: any, i: number) => ({
      id: n.id || `node_${i}`,
      name: n.name || n.type,
      type: n.type,
      params: { ...(n.params || {}) },
    }))
  },
)

function addNode(act: ActionMeta) {
  const defaults: Record<string, any> = {}
  for (const p of act.params || []) {
    if (p.default !== undefined) defaults[p.id] = p.default
  }
  nodes.value.push({
    id: `${act.type}_${Date.now().toString(36)}${nodes.value.length}`,
    name: act.name,
    type: act.type,
    params: defaults,
  })
}

function removeNode(idx: number) {
  nodes.value.splice(idx, 1)
}

function move(idx: number, delta: number) {
  const target = idx + delta
  if (target < 0 || target >= nodes.value.length) return
  const list = nodes.value
  ;[list[idx], list[target]] = [list[target], list[idx]]
}

function buildFlows(list: any[]) {
  const flows: any[] = []
  for (let i = 0; i < list.length - 1; i += 1) {
    flows.push({ source: list[i].id, target: list[i + 1].id })
  }
  return flows
}

async function save() {
  if (!form.name.trim()) {
    error.value = '请填写工作流名称'
    return
  }
  if (form.trigger_type === 'timer' && !form.timer.trim()) {
    error.value = '定时触发需要填写 Cron 表达式'
    return
  }
  saving.value = true
  error.value = ''
  try {
    const payload: any = {
      name: form.name.trim(),
      description: form.description,
      trigger_type: form.trigger_type,
      event_type: form.event_type,
      timer: form.timer,
      actions: nodes.value,
      flows: buildFlows(nodes.value),
    }
    if (props.workflow?.id) await workflowApi.update(props.workflow.id, payload)
    else await workflowApi.create(payload)
    emit('saved')
    emit('update:modelValue', false)
  } catch (e: any) {
    error.value = e?.message || String(e)
  } finally {
    saving.value = false
  }
}
</script>

<style scoped>
.dlg-title { display: flex; align-items: center; font-size: 15px; font-weight: 600; padding: 14px 18px; }
.presets { display: flex; gap: 6px; flex-wrap: wrap; margin-top: 8px; }
.section-head {
  display: flex; align-items: center; gap: 8px;
  margin: 16px 0 10px; font-size: 12px; font-weight: 600; color: rgba(255, 255, 255, 0.8);
}
.node-box { border: 1px solid rgba(255, 255, 255, 0.08); border-radius: 10px; margin-bottom: 10px; background: #141416; }
.node-head { display: flex; align-items: center; gap: 6px; padding: 8px 10px; }
.node-title { font-size: 12px; font-weight: 600; }
.node-body { padding: 4px 12px 10px; }
.node-body.muted { font-size: 11px; color: rgba(255, 255, 255, 0.35); }
.empty { padding: 22px; text-align: center; font-size: 12px; color: rgba(255, 255, 255, 0.35); }
</style>
