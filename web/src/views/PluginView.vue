<template>
  <div class="page">
    <div class="page-head">
      <div>
        <div class="page-title">插件管理</div>
        <div class="page-sub">movie-ext 内置插件与用户插件 · 契约对齐 MoviePilot</div>
      </div>
      <v-spacer />
      <v-chip v-if="capabilities" size="small" variant="tonal" color="info">
        契约 {{ capabilities.contract }}
      </v-chip>
    </div>

    <div class="stat-strip">
      <div v-for="box in statBoxes" :key="box.label" class="stat-box">
        <div class="stat-value" :style="{ color: box.color }">{{ box.value }}</div>
        <div class="stat-label">{{ box.label }}</div>
      </div>
    </div>

    <div class="toolbar">
      <v-text-field
        v-model="keyword"
        density="compact"
        variant="outlined"
        hide-details
        placeholder="搜索插件名称 / ID / 描述"
        prepend-inner-icon="mdi-magnify"
        style="max-width: 300px"
      />
      <v-btn-toggle v-model="filter" density="compact" variant="text" divided mandatory>
        <v-btn value="all" size="small">全部</v-btn>
        <v-btn value="enabled" size="small">已启用</v-btn>
        <v-btn value="disabled" size="small">已停用</v-btn>
        <v-btn value="builtin" size="small">内置</v-btn>
        <v-btn value="user" size="small">用户</v-btn>
      </v-btn-toggle>
      <v-spacer />
      <v-btn size="small" variant="text" prepend-icon="mdi-refresh" :loading="loading" @click="load(true)">刷新</v-btn>
      <v-btn size="small" color="primary" variant="flat" prepend-icon="mdi-plus" @click="installOpen = true">安装插件</v-btn>
    </div>

    <v-alert v-if="error" type="error" variant="tonal" density="compact" class="mb-3">{{ error }}</v-alert>
    <v-progress-linear v-if="loading && !plugins.length" indeterminate color="primary" />

    <div v-if="filtered.length" class="card-grid">
      <PluginCard
        v-for="plugin in filtered"
        :key="plugin.id"
        :plugin="plugin"
        :busy="busyId === plugin.id"
        @toggle="(v) => toggle(plugin, v)"
        @config="openConfig(plugin)"
        @detail="openDetail(plugin)"
        @page="openPage(plugin)"
        @remove="askRemove(plugin)"
        @invoke="(act) => openAction(plugin, act)"
      />
    </div>
    <div v-else-if="!loading" class="empty">没有匹配的插件</div>

    <PluginConfigDialog v-model="configOpen" :plugin="current" @saved="load()" />
    <PluginDetailDialog v-model="detailOpen" :plugin="current" />
    <PluginPageDialog v-model="pageOpen" :plugin="current" />
    <PluginActionDialog v-model="actionOpen" :plugin="current" :action="currentAction" />
    <PluginInstallDialog v-model="installOpen" @saved="load(true)" />

    <v-dialog v-model="removeOpen" max-width="420">
      <v-card color="surface" rounded="lg">
        <v-card-title class="confirm-title">卸载插件</v-card-title>
        <v-card-text class="confirm-text">
          确认卸载用户插件「{{ current?.plugin_name || current?.id }}」？插件文件将从 state/mp_plugins 删除，配置一并清除。
        </v-card-text>
        <v-card-actions>
          <v-spacer />
          <v-btn variant="text" @click="removeOpen = false">取消</v-btn>
          <v-btn color="error" variant="flat" :loading="removing" @click="doRemove">卸载</v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>

    <v-snackbar v-model="toast.open" :color="toast.color" timeout="2400" location="bottom right">
      {{ toast.text }}
    </v-snackbar>
  </div>
</template>

<script lang="ts" setup>
import { computed, onMounted, ref } from 'vue'
import PluginCard from '../components/PluginCard.vue'
import PluginConfigDialog from '../components/PluginConfigDialog.vue'
import PluginDetailDialog from '../components/PluginDetailDialog.vue'
import PluginPageDialog from '../components/PluginPageDialog.vue'
import PluginActionDialog from '../components/PluginActionDialog.vue'
import PluginInstallDialog from '../components/PluginInstallDialog.vue'
import pluginApi from '../api/plugin'
import type { Plugin, PluginAction } from '../api/types'

const plugins = ref<Plugin[]>([])
const stats = ref({ total: 0, enabled: 0, disabled: 0, builtin: 0 })
const capabilities = ref<any>(null)
const loading = ref(false)
const error = ref('')
const keyword = ref('')
const filter = ref<'all' | 'enabled' | 'disabled' | 'builtin' | 'user'>('all')
const busyId = ref('')

const current = ref<Plugin | null>(null)
const currentAction = ref<PluginAction | null>(null)
const configOpen = ref(false)
const detailOpen = ref(false)
const pageOpen = ref(false)
const actionOpen = ref(false)
const installOpen = ref(false)
const removeOpen = ref(false)
const removing = ref(false)
const toast = ref({ open: false, text: '', color: 'success' })

const statBoxes = computed(() => [
  { label: '插件总数', value: stats.value.total, color: '#e6e6e8' },
  { label: '已启用', value: stats.value.enabled, color: '#3fb950' },
  { label: '已停用', value: stats.value.disabled, color: '#8b949e' },
  { label: '内置插件', value: stats.value.builtin, color: '#5b8def' },
])

const filtered = computed(() => {
  const kw = keyword.value.trim().toLowerCase()
  return plugins.value.filter((p: any) => {
    if (filter.value === 'enabled' && !p.state) return false
    if (filter.value === 'disabled' && p.state) return false
    if (filter.value === 'builtin' && !p.builtin) return false
    if (filter.value === 'user' && p.builtin) return false
    if (!kw) return true
    return [p.id, p.plugin_name, p.plugin_desc, p.plugin_author]
      .filter(Boolean)
      .some((v: string) => String(v).toLowerCase().includes(kw))
  })
})

function notify(text: string, color = 'success') {
  toast.value = { open: true, text, color }
}

async function load(refresh = false) {
  loading.value = true
  error.value = ''
  try {
    const [list, stat, cap] = await Promise.all([
      pluginApi.list(refresh) as any,
      pluginApi.statistic() as any,
      pluginApi.capabilities().catch(() => null) as any,
    ])
    plugins.value = Array.isArray(list) ? list : []
    if (stat) stats.value = stat
    if (cap) capabilities.value = cap
  } catch (e: any) {
    error.value = e?.message || String(e)
  } finally {
    loading.value = false
  }
}

async function toggle(plugin: Plugin, enabled: boolean) {
  busyId.value = plugin.id
  try {
    await pluginApi.save(plugin.id, { enabled })
    ;(plugin as any).state = enabled
    notify(`${plugin.plugin_name || plugin.id} 已${enabled ? '启用' : '停用'}`)
    const stat: any = await pluginApi.statistic()
    if (stat) stats.value = stat
  } catch (e: any) {
    notify(e?.message || '操作失败', 'error')
    await load()
  } finally {
    busyId.value = ''
  }
}

function openConfig(plugin: Plugin) {
  current.value = plugin
  configOpen.value = true
}
function openDetail(plugin: Plugin) {
  current.value = plugin
  detailOpen.value = true
}
function openPage(plugin: Plugin) {
  current.value = plugin
  pageOpen.value = true
}
function openAction(plugin: Plugin, act: PluginAction) {
  current.value = plugin
  currentAction.value = act
  actionOpen.value = true
}
function askRemove(plugin: Plugin) {
  current.value = plugin
  removeOpen.value = true
}
async function doRemove() {
  if (!current.value) return
  removing.value = true
  try {
    await pluginApi.remove(current.value.id)
    notify('插件已卸载')
    removeOpen.value = false
    await load(true)
  } catch (e: any) {
    notify(e?.message || '卸载失败', 'error')
  } finally {
    removing.value = false
  }
}

onMounted(() => load())
</script>

<style scoped>
.card-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(360px, 1fr));
  gap: 12px;
}
.confirm-title { font-size: 15px; font-weight: 600; padding: 16px 18px 6px; }
.confirm-text { font-size: 13px; line-height: 1.7; color: rgba(255, 255, 255, 0.7); }
</style>
