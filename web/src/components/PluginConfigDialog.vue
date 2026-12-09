<template>
  <v-dialog :model-value="modelValue" max-width="620" @update:model-value="(v: any) => emit('update:modelValue', v)">
    <v-card color="surface" rounded="lg">
      <v-card-title class="dlg-title">
        <v-icon size="18" color="primary" class="mr-2">mdi-cog-outline</v-icon>
        配置 · {{ plugin?.plugin_name || plugin?.id }}
      </v-card-title>
      <v-divider class="opacity-10" />
      <v-card-text class="pt-4">
        <v-progress-linear v-if="loading" indeterminate color="primary" class="mb-3" />
        <DynamicForm v-model="form" :fields="fields" />
      </v-card-text>
      <v-divider class="opacity-10" />
      <v-card-actions>
        <v-btn variant="text" color="warning" size="small" :disabled="saving" @click="resetConfig">恢复默认</v-btn>
        <v-spacer />
        <v-btn variant="text" @click="emit('update:modelValue', false)">取消</v-btn>
        <v-btn color="primary" variant="flat" :loading="saving" @click="save">保存</v-btn>
      </v-card-actions>
    </v-card>
  </v-dialog>
</template>

<script lang="ts" setup>
import { ref, watch } from 'vue'
import DynamicForm from './DynamicForm.vue'
import pluginApi from '../api/plugin'
import type { FormField, Plugin } from '../api/types'

const props = defineProps<{ modelValue: boolean; plugin: Plugin | null }>()
const emit = defineEmits<{ 'update:modelValue': [boolean]; saved: [] }>()

const fields = ref<FormField[]>([])
const form = ref<Record<string, any>>({})
const loading = ref(false)
const saving = ref(false)

watch(
  () => props.modelValue,
  async (open) => {
    if (!open || !props.plugin) return
    loading.value = true
    fields.value = []
    try {
      const data: any = await pluginApi.form(props.plugin.id)
      fields.value = Array.isArray(data) ? data : []
      form.value = { ...(props.plugin.config || {}) }
      for (const f of fields.value) {
        if (form.value[f.id] === undefined && f.default !== undefined) form.value[f.id] = f.default
      }
    } finally {
      loading.value = false
    }
  },
)

async function save() {
  if (!props.plugin) return
  saving.value = true
  try {
    await pluginApi.save(props.plugin.id, { config: form.value })
    emit('saved')
    emit('update:modelValue', false)
  } finally {
    saving.value = false
  }
}

async function resetConfig() {
  if (!props.plugin) return
  saving.value = true
  try {
    await pluginApi.reset(props.plugin.id)
    form.value = {}
    emit('saved')
  } finally {
    saving.value = false
  }
}
</script>

<style scoped>
.dlg-title { display: flex; align-items: center; font-size: 15px; font-weight: 600; padding: 14px 18px; }
</style>
