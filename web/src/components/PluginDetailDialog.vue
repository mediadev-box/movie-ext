<template>
  <v-dialog :model-value="modelValue" max-width="720" @update:model-value="(v: any) => emit('update:modelValue', v)">
    <v-card color="surface" rounded="lg">
      <v-card-title class="dlg-title">
        <v-icon size="18" color="primary" class="mr-2">mdi-information-outline</v-icon>
        详情 · {{ plugin?.plugin_name || plugin?.id }}
      </v-card-title>
      <v-divider class="opacity-10" />
      <v-card-text class="pt-4">
        <v-table density="compact" class="detail-table">
          <tbody>
            <tr v-for="row in rows" :key="row.k">
              <td class="k">{{ row.k }}</td>
              <td class="v mono">{{ row.v }}</td>
            </tr>
          </tbody>
        </v-table>
        <div v-if="actions.length" class="section-title">插件动作</div>
        <div v-for="act in actions" :key="act.action_id || act.id" class="act-row">
          <v-icon size="14" color="secondary">mdi-flash-outline</v-icon>
          <span class="act-name">{{ act.name || act.action_id }}</span>
          <span class="act-id mono">{{ act.action_id || act.id }}</span>
          <span class="act-desc">{{ act.desc }}</span>
        </div>
        <template v-if="readme">
          <div class="section-title">说明</div>
          <pre class="readme">{{ readme }}</pre>
        </template>
      </v-card-text>
      <v-card-actions>
        <v-spacer />
        <v-btn variant="text" @click="emit('update:modelValue', false)">关闭</v-btn>
      </v-card-actions>
    </v-card>
  </v-dialog>
</template>

<script lang="ts" setup>
import { computed, ref, watch } from 'vue'
import pluginApi from '../api/plugin'
import type { Plugin, PluginAction } from '../api/types'

const props = defineProps<{ modelValue: boolean; plugin: Plugin | null }>()
const emit = defineEmits<{ 'update:modelValue': [boolean] }>()

const readme = ref('')

const rows = computed(() => {
  const p: any = props.plugin || {}
  return [
    { k: '插件 ID', v: p.id || '-' },
    { k: '版本', v: p.plugin_version || '-' },
    { k: '作者', v: p.plugin_author || '-' },
    { k: '状态', v: p.state ? '已启用' : '已停用' },
    { k: '来源', v: p.builtin ? '内置插件' : '用户插件' },
    { k: '契约版本', v: p.contract || '-' },
    { k: '运行时状态', v: p.runtime_status || '-' },
    { k: '配置前缀', v: p.plugin_config_prefix || '-' },
    { k: '安装时间', v: p.add_time || '-' },
    { k: '仓库', v: p.repo_url || '-' },
  ]
})

const actions = computed<PluginAction[]>(() => (props.plugin?.actions || []) as PluginAction[])

watch(
  () => props.modelValue,
  async (open) => {
    readme.value = ''
    if (!open || !props.plugin) return
    try {
      const data: any = await pluginApi.readme(props.plugin.id)
      readme.value = typeof data === 'string' ? data : (data?.readme || '')
    } catch {
      readme.value = ''
    }
  },
)
</script>

<style scoped>
.dlg-title { display: flex; align-items: center; font-size: 15px; font-weight: 600; padding: 14px 18px; }
.detail-table { background: transparent; }
.k { width: 130px; color: rgba(255, 255, 255, 0.5); font-size: 12px; }
.v { font-size: 12px; word-break: break-all; }
.section-title { margin: 16px 0 8px; font-size: 12px; font-weight: 600; color: rgba(255, 255, 255, 0.75); }
.act-row { display: flex; align-items: center; gap: 8px; padding: 6px 0; font-size: 12px; flex-wrap: wrap; }
.act-name { font-weight: 500; }
.act-id { color: rgba(255, 255, 255, 0.4); }
.act-desc { color: rgba(255, 255, 255, 0.55); }
.readme {
  white-space: pre-wrap; font-size: 12px; line-height: 1.6;
  color: rgba(255, 255, 255, 0.65); background: #141416; padding: 10px 12px; border-radius: 8px;
  max-height: 220px; overflow: auto;
}
</style>
