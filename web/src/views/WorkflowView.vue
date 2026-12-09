<template>
  <div class="page">
    <div class="page-head">
      <div>
        <div class="page-title">工作流</div>
        <div class="page-sub">动作编排与定时调度 · 与 MoviePilot 工作流同构</div>
      </div>
      <v-spacer />
      <v-btn size="small" variant="text" prepend-icon="mdi-refresh" :loading="loading" @click="load()">刷新</v-btn>
      <v-btn size="small" color="primary" variant="flat" prepend-icon="mdi-plus" @click="openCreate">新建工作流</v-btn>
    </div>

    <div class="stat-strip">
      <div class="stat-box">
        <div class="stat-value">{{ workflows.length }}</div>
        <div class="stat-label">工作流总数</div>
      </div>
      <div class="stat-box">
        <div class="stat-value" style="color: #3fb950">{{ runningCount }}</div>
        <div class="stat-label">运行中</div>
      </div>
      <div class="stat-box">
        <div class="stat-value" style="color: #5b8def">{{ timerCount }}</div>
        <div class="stat-label">定时任务</div>
      </div>
      <div class="stat-box" style="min-width: 190px">
        <div class="stat-value" style="font-size: 14px; color: #8a7cff">
          <v-icon size="14">mdi-timer-cog-outline</v-icon>
          {{ scheduler?.enabled ? '调度器运行中' : '调度器未启动' }}
        </div>
        <div class="stat-label mono">
          tick {{ scheduler?.tick_seconds || 0 }}s · 并发 {{ scheduler?.max_concurrent || 0 }} · 上次
          {{ shortTime(scheduler?.last_tick) }}
        </div>
      </div>
    </div>

    <v-alert v-if="scheduler?.last_error" type="warning" variant="tonal" density="compact" class="mb-3">
      调度器异常：{{ scheduler.last_error }}
    </v-alert>
    <v-alert v-if="error" type="error" variant="tonal" density="compact" class="mb-3">{{ error }}</v-alert>
    <v-progress-linear v-if="loading && !workflows.length" indeterminate color="primary" />

    <div class="wf-list">
      <WorkflowCard
        v-for="wf in workflows"
        :key="wf.id"
        :workflow="wf"
        :scheduler-item="schedulerMap[wf.id]"
        :busy="busyId === wf.id"
        @run="run(wf)"
        @pause="pause(wf)"
        @resume="resume(wf)"
        @reset="reset(wf)"
        @edit="openEdit(wf)"
        @detail="openDetail(wf)"
        @remove="askRemove(wf)"
      />
    </div>
    <div v-if="!workflows.length && !loading" class="empty">还没有工作流，点击「新建工作流」开始编排</div>

    <WorkflowEditDialog
      v-model="editOpen"
      :workflow="current"
      :actions-meta="actionsMeta"
      :event-types="eventTypes"
      @saved="load()"
    />
    <WorkflowDetailDialog v-model="detailOpen" :workflow="current" :scheduler-item="current ? schedulerMap[current.id] : undefined" />

    <v-dialog v-model="removeOpen" max-width="420">
      <v-card color="surface" rounded="lg">
        <v-card-title class="confirm-title">删除工作流</v-card-title>
        <v-card-text class="confirm-text">确认删除「{{ current?.name }}」？工作流定义与执行状态一并清除，操作不可恢复。</v-card-text>
        <v-card-actions>
          <v-spacer />
          <v-btn variant="text" @click="removeOpen = false">取消</v-btn>
          <v-btn color="error" variant="flat" :loading="removing" @click="doRemove">删除</v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>

    <v-snackbar v-model="toast.open" :color="toast.color" timeout="2400" location="bottom right">{{ toast.text }}</v-snackbar>
  </div>
</template>

<script lang="ts" setup>
import { computed, onMounted, ref } from 'vue'
import WorkflowCard from '../components/WorkflowCard.vue'
import WorkflowEditDialog from '../components/WorkflowEditDialog.vue'
import WorkflowDetailDialog from '../components/WorkflowDetailDialog.vue'
import workflowApi from '../api/workflow'
import type { ActionMeta, SchedulerStatus, Workflow } from '../api/types'

const workflows = ref<Workflow[]>([])
const scheduler = ref<SchedulerStatus | null>(null)
const actionsMeta = ref<ActionMeta[]>([])
const eventTypes = ref<string[]>([])
const loading = ref(false)
const error = ref('')
const busyId = ref('')

const current = ref<Workflow | null>(null)
const editOpen = ref(false)
const detailOpen = ref(false)
const removeOpen = ref(false)
const removing = ref(false)
const toast = ref({ open: false, text: '', color: 'success' })

const schedulerMap = computed<Record<string, any>>(() => {
  const map: Record<string, any> = {}
  for (const item of scheduler.value?.items || []) map[item.id] = item
  return map
})
const runningCount = computed(() => workflows.value.filter((w) => w.state === 'R').length)
const timerCount = computed(() => workflows.value.filter((w) => w.trigger_type === 'timer').length)

function shortTime(v?: string) {
  if (!v) return '-'
  return v.replace('T', ' ').slice(0, 19)
}

function notify(text: string, color = 'success') {
  toast.value = { open: true, text, color }
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    const [list, status, metas, events] = await Promise.all([
      workflowApi.list() as any,
      workflowApi.timerStatus().catch(() => null) as any,
      workflowApi.actions().catch(() => []) as any,
      workflowApi.eventTypes().catch(() => []) as any,
    ])
    workflows.value = Array.isArray(list) ? list : []
    scheduler.value = status
    actionsMeta.value = Array.isArray(metas) ? metas : []
    eventTypes.value = Array.isArray(events) ? events : []
  } catch (e: any) {
    error.value = e?.message || String(e)
  } finally {
    loading.value = false
  }
}

function openCreate() {
  current.value = null
  editOpen.value = true
}
function openEdit(wf: Workflow) {
  current.value = wf
  editOpen.value = true
}
function openDetail(wf: Workflow) {
  current.value = wf
  detailOpen.value = true
}
function askRemove(wf: Workflow) {
  current.value = wf
  removeOpen.value = true
}

async function run(wf: Workflow) {
  busyId.value = wf.id
  try {
    await workflowApi.run(wf.id)
    notify(`「${wf.name}」已触发运行`)
    await load()
  } catch (e: any) {
    notify(e?.message || '运行失败', 'error')
  } finally {
    busyId.value = ''
  }
}
async function pause(wf: Workflow) {
  await patchState(wf, () => workflowApi.pause(wf.id), '已暂停')
}
async function resume(wf: Workflow) {
  await patchState(wf, () => workflowApi.start(wf.id), '已恢复')
}
async function reset(wf: Workflow) {
  await patchState(wf, () => workflowApi.reset(wf.id), '执行状态已重置')
}
async function patchState(wf: Workflow, fn: () => Promise<any>, text: string) {
  busyId.value = wf.id
  try {
    await fn()
    notify(`「${wf.name}」${text}`)
    await load()
  } catch (e: any) {
    notify(e?.message || '操作失败', 'error')
  } finally {
    busyId.value = ''
  }
}
async function doRemove() {
  if (!current.value) return
  removing.value = true
  try {
    await workflowApi.remove(current.value.id)
    notify('工作流已删除')
    removeOpen.value = false
    await load()
  } catch (e: any) {
    notify(e?.message || '删除失败', 'error')
  } finally {
    removing.value = false
  }
}

onMounted(() => load())
</script>

<style scoped>
.wf-list { display: flex; flex-direction: column; gap: 10px; }
.confirm-title { font-size: 15px; font-weight: 600; padding: 16px 18px 6px; }
.confirm-text { font-size: 13px; line-height: 1.7; color: rgba(255, 255, 255, 0.7); }
</style>
