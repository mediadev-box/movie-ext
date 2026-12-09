<template>
  <v-dialog :model-value="modelValue" max-width="600" @update:model-value="(v: any) => emit('update:modelValue', v)">
    <v-card color="surface" rounded="lg">
      <v-card-title class="dlg-title">
        <v-icon size="18" color="secondary" class="mr-2">mdi-flash-outline</v-icon>
        执行动作 · {{ action?.name || action?.action_id }}
      </v-card-title>
      <v-divider class="opacity-10" />
      <v-card-text class="pt-4">
        <div class="hint mb-3">{{ action?.desc }}</div>
        <DynamicForm v-model="payload" :fields="fields" />
        <template v-if="result">
          <div class="section-title">执行结果</div>
          <pre class="result">{{ result }}</pre>
        </template>
      </v-card-text>
      <v-card-actions>
        <v-spacer />
        <v-btn variant="text" @click="emit('update:modelValue', false)">关闭</v-btn>
        <v-btn color="secondary" :loading="busy" @click="run">执行</v-btn>
      </v-card-actions>
    </v-card>
  </v-dialog>
</template>

<script lang="ts" setup>
import { computed, ref } from 'vue'
import DynamicForm from './DynamicForm.vue'
import pluginApi from '../api/plugin'
import type { FormField, Plugin, PluginAction } from '../api/types'

const props = defineProps<{ modelValue: boolean; plugin: Plugin | null; action: PluginAction | null }>()
const emit = defineEmits<{ 'update:modelValue': [boolean] }>()

const payload = ref<Record<string, any>>({})
const busy = ref(false)
const result = ref('')

const fields = computed<FormField[]>(() => (props.action?.params || []) as FormField[])

async function run() {
  if (!props.plugin || !props.action) return
  busy.value = true
  result.value = ''
  try {
    const actionId = props.action.action_id || props.action.id
    const data: any = await pluginApi.execute(props.plugin.id, actionId, payload.value)
    result.value = JSON.stringify(data, null, 2)
  } catch (e: any) {
    result.value = `执行失败：${e?.message || e}`
  } finally {
    busy.value = false
  }
}
</script>

<style scoped>
.dlg-title { display: flex; align-items: center; font-size: 15px; font-weight: 600; padding: 14px 18px; }
.hint { font-size: 12px; color: rgba(255, 255, 255, 0.5); }
.section-title { margin: 14px 0 6px; font-size: 12px; font-weight: 600; }
.result {
  white-space: pre-wrap; font-size: 11px; line-height: 1.6; max-height: 220px; overflow: auto;
  background: #141416; padding: 10px 12px; border-radius: 8px; color: rgba(255, 255, 255, 0.7);
}
</style>
