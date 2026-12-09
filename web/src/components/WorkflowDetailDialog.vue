<template>
  <v-dialog :model-value="modelValue" max-width="760" scrollable @update:model-value="(v: any) => emit('update:modelValue', v)">
    <v-card color="surface" rounded="lg">
      <v-card-title class="dlg-title">
        <v-icon size="18" color="primary" class="mr-2">mdi-text-box-search-outline</v-icon>
        运行详情 · {{ workflow?.name }}
      </v-card-title>
      <v-divider class="opacity-10" />
      <v-card-text class="pt-4" style="max-height: 66vh">
        <v-table density="compact" class="detail-table">
          <tbody>
            <tr><td class="k">工作流 ID</td><td class="v mono">{{ workflow?.id }}</td></tr>
            <tr><td class="k">状态</td><td class="v">{{ workflow?.state }}</td></tr>
            <tr><td class="k">触发方式</td><td class="v">{{ workflow?.trigger_type }}{{ workflow?.timer ? ` · ${workflow.timer}` : '' }}</td></tr>
            <tr><td class="k">运行次数</td><td class="v">{{ workflow?.run_count }}</td></tr>
            <tr><td class="k">上次运行</td><td class="v">{{ workflow?.last_time || '-' }}</td></tr>
            <tr><td class="k">当前动作</td><td class="v">{{ workflow?.current_action || '-' }}</td></tr>
            <tr><td class="k">结果</td><td class="v">{{ workflow?.result || '-' }}</td></tr>
          </tbody>
        </v-table>

        <div class="section-title">节点执行状态</div>
        <div v-if="nodeRows.length">
          <div v-for="row in nodeRows" :key="row.id" class="node-row">
            <v-icon size="12" :color="row.ok ? 'success' : 'error'">{{ row.ok ? 'mdi-check-circle' : 'mdi-alert-circle' }}</v-icon>
            <span class="node-name">{{ row.name }}</span>
            <span class="node-msg">{{ row.msg }}</span>
          </div>
        </div>
        <div v-else class="muted">暂无执行记录</div>

        <div class="section-title">调度信息</div>
        <div class="muted mono">
          next={{ schedulerItem?.next_fire || '-' }} · last={{ schedulerItem?.last_fire || '-' }} ·
          last_state={{ schedulerItem?.last_state || '-' }}
        </div>
      </v-card-text>
      <v-card-actions>
        <v-spacer />
        <v-btn variant="text" @click="emit('update:modelValue', false)">关闭</v-btn>
      </v-card-actions>
    </v-card>
  </v-dialog>
</template>

<script lang="ts" setup>
import { computed } from 'vue'
import type { Workflow, SchedulerWorkflowInfo } from '../api/types'

const props = defineProps<{
  modelValue: boolean
  workflow: Workflow | null
  schedulerItem?: SchedulerWorkflowInfo
}>()
const emit = defineEmits<{ 'update:modelValue': [boolean] }>()

const nodeRows = computed(() => {
  const state: any = (props.workflow as any)?.execution_state || {}
  const nodes = state.nodes || {}
  const defs = ((props.workflow as any)?.actions || []) as any[]
  return defs.map((n: any, i: number) => {
    const st = nodes[n.id] || nodes[`node_${i}`] || {}
    return {
      id: n.id || `node_${i}`,
      name: n.name || n.type || `节点 ${i}`,
      ok: st.state !== 'F' && !st.error,
      msg: st.error || st.message || st.result || (st.state ? String(st.state) : '未执行'),
    }
  })
})
</script>

<style scoped>
.dlg-title { display: flex; align-items: center; font-size: 15px; font-weight: 600; padding: 14px 18px; }
.detail-table { background: transparent; }
.k { width: 120px; font-size: 12px; color: rgba(255, 255, 255, 0.5); }
.v { font-size: 12px; word-break: break-all; }
.section-title { margin: 16px 0 8px; font-size: 12px; font-weight: 600; color: rgba(255, 255, 255, 0.75); }
.node-row { display: flex; align-items: flex-start; gap: 8px; padding: 5px 0; font-size: 12px; }
.node-name { min-width: 120px; font-weight: 500; }
.node-msg { color: rgba(255, 255, 255, 0.55); word-break: break-all; }
.muted { font-size: 12px; color: rgba(255, 255, 255, 0.4); }
</style>
