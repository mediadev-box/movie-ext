<template>
  <v-card class="wf-card" variant="flat" rounded="lg">
    <div class="wf-head">
      <v-icon size="14" :color="stateColor" class="state-dot">mdi-circle</v-icon>
      <span class="wf-name">{{ workflow.name || workflow.id }}</span>
      <v-chip size="x-small" variant="tonal" :color="stateColor">{{ stateText }}</v-chip>
      <v-chip size="x-small" variant="tonal" color="info">
        {{ triggerText }}
      </v-chip>
      <v-chip v-if="workflow.trigger_type === 'timer' && workflow.timer" size="x-small" variant="text" class="mono">
        {{ workflow.timer }}
      </v-chip>
      <v-spacer />
      <span class="wf-count">已运行 {{ workflow.run_count || 0 }} 次</span>
    </div>
    <div v-if="workflow.description" class="wf-desc">{{ workflow.description }}</div>

    <div class="wf-flow">
      <template v-for="(node, idx) in nodes" :key="node.id || idx">
        <span class="node-chip">
          <v-icon size="12">{{ actionIcon(node.type) }}</v-icon>
          {{ node.name || node.type }}
        </span>
        <v-icon v-if="idx < nodes.length - 1" size="12" class="arrow">mdi-arrow-right</v-icon>
      </template>
      <span v-if="!nodes.length" class="wf-empty">尚未编排动作节点</span>
    </div>

    <div class="wf-meta">
      <span v-if="schedulerItem?.next_fire"><v-icon size="12">mdi-clock-outline</v-icon> 下次 {{ schedulerItem.next_fire }}</span>
      <span v-if="workflow.last_time"><v-icon size="12">mdi-history</v-icon> 上次 {{ workflow.last_time }}</span>
      <span v-if="workflow.current_action"><v-icon size="12">mdi-play-circle-outline</v-icon> 当前 {{ workflow.current_action }}</span>
      <span v-if="workflow.result" class="result">{{ workflow.result }}</span>
      <span v-if="schedulerItem?.last_error" class="err">{{ schedulerItem.last_error }}</span>
    </div>

    <v-divider class="opacity-10" />
    <v-card-actions class="wf-ops">
      <v-btn size="small" variant="text" color="success" prepend-icon="mdi-play" :loading="busy" @click="emit('run')">运行</v-btn>
      <v-btn
        v-if="workflow.state === 'P'"
        size="small" variant="text" color="warning" prepend-icon="mdi-play-circle" @click="emit('resume')"
      >恢复</v-btn>
      <v-btn v-else size="small" variant="text" prepend-icon="mdi-pause" @click="emit('pause')">暂停</v-btn>
      <v-btn size="small" variant="text" prepend-icon="mdi-restore" @click="emit('reset')">重置</v-btn>
      <v-btn size="small" variant="text" prepend-icon="mdi-pencil-outline" @click="emit('edit')">编辑</v-btn>
      <v-btn size="small" variant="text" prepend-icon="mdi-text-box-search-outline" @click="emit('detail')">详情</v-btn>
      <v-spacer />
      <v-btn size="small" variant="text" color="error" prepend-icon="mdi-delete-outline" @click="emit('remove')">删除</v-btn>
    </v-card-actions>
  </v-card>
</template>

<script lang="ts" setup>
import { computed } from 'vue'
import type { Workflow, SchedulerWorkflowInfo } from '../api/types'

const props = defineProps<{
  workflow: Workflow
  schedulerItem?: SchedulerWorkflowInfo
  busy?: boolean
}>()
const emit = defineEmits<{
  run: []
  pause: []
  resume: []
  reset: []
  edit: []
  detail: []
  remove: []
}>()

const STATE_MAP: Record<string, { text: string; color: string }> = {
  S: { text: '待运行', color: 'info' },
  R: { text: '运行中', color: 'success' },
  F: { text: '失败', color: 'error' },
  P: { text: '已暂停', color: 'warning' },
  W: { text: '等待中', color: 'secondary' },
}
const stateText = computed(() => STATE_MAP[props.workflow.state]?.text || props.workflow.state || '待运行')
const stateColor = computed(() => STATE_MAP[props.workflow.state]?.color || 'info')
const triggerText = computed(() => {
  const map: Record<string, string> = { manual: '手动触发', timer: '定时触发', event: '事件触发' }
  const base = map[props.workflow.trigger_type] || props.workflow.trigger_type || '手动触发'
  if (props.workflow.trigger_type === 'event' && props.workflow.event_type) return `${base} · ${props.workflow.event_type}`
  return base
})
const nodes = computed(() => (props.workflow.actions || []) as any[])

const ICONS: Record<string, string> = {
  fetchRss: 'mdi-rss',
  fetchTorrents: 'mdi-magnet-on',
  fetchDownloads: 'mdi-download-outline',
  fetchMedias: 'mdi-movie-search-outline',
  addDownload: 'mdi-download',
  addSubscribe: 'mdi-bell-plus-outline',
  filterTorrents: 'mdi-filter-variant',
  filterMedias: 'mdi-filter-outline',
  scanFile: 'mdi-folder-search-outline',
  scrapeFile: 'mdi-image-search-outline',
  transferFile: 'mdi-folder-move-outline',
  sendMessage: 'mdi-send-outline',
  sendEvent: 'mdi-broadcast',
  invokePlugin: 'mdi-puzzle-outline',
  note: 'mdi-note-text-outline',
}
function actionIcon(type?: string) {
  return ICONS[type || ''] || 'mdi-circle-small'
}
</script>

<style scoped>
.wf-card { background: #1b1b1d; border: 1px solid rgba(255, 255, 255, 0.07); }
.wf-head { display: flex; align-items: center; gap: 8px; padding: 12px 14px 6px; }
.wf-name { font-size: 14px; font-weight: 600; }
.wf-count { font-size: 11px; color: rgba(255, 255, 255, 0.45); }
.wf-desc { padding: 0 14px 4px; font-size: 12px; color: rgba(255, 255, 255, 0.55); }
.wf-flow {
  display: flex; align-items: center; flex-wrap: wrap; gap: 6px;
  padding: 8px 14px 4px;
}
.node-chip {
  display: inline-flex; align-items: center; gap: 4px;
  font-size: 11px; padding: 3px 8px; border-radius: 6px;
  background: rgba(91, 141, 239, 0.12); color: #c9d6f5;
}
.arrow { color: rgba(255, 255, 255, 0.3); }
.wf-empty { font-size: 11px; color: rgba(255, 255, 255, 0.35); }
.wf-meta {
  display: flex; align-items: center; gap: 14px; flex-wrap: wrap;
  padding: 6px 14px 10px; font-size: 11px; color: rgba(255, 255, 255, 0.45);
}
.wf-meta > span { display: inline-flex; align-items: center; gap: 4px; }
.wf-meta .result { color: rgba(63, 185, 80, 0.85); }
.wf-meta .err { color: rgba(248, 81, 73, 0.9); }
.wf-ops { padding: 4px 8px 8px; }
</style>
