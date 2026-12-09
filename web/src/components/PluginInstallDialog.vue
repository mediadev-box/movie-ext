<template>
  <v-dialog :model-value="modelValue" max-width="560" @update:model-value="(v: any) => emit('update:modelValue', v)">
    <v-card color="surface" rounded="lg">
      <v-card-title class="dlg-title">
        <v-icon size="18" color="primary" class="mr-2">mdi-package-variant-closed-plus</v-icon>
        安装 / 启用插件
      </v-card-title>
      <v-divider class="opacity-10" />
      <v-card-text class="pt-4">
        <v-text-field v-model="pluginId" label="插件 ID" density="compact" variant="outlined" hide-details class="mb-3" />
        <v-radio-group v-model="mode" density="compact" hide-details class="mb-3">
          <v-radio value="url" label="从 URL 安装（zip）" />
          <v-radio value="path" label="从本地路径安装（zip）" />
        </v-radio-group>
        <v-text-field
          v-model="source"
          :label="mode === 'url' ? 'https://.../plugin.zip' : '/path/to/plugin.zip'"
          density="compact"
          variant="outlined"
          hide-details
        />
        <div class="hint">留空并填写插件 ID 表示仅启用已有插件；内置插件不可覆盖。</div>
        <v-alert v-if="error" type="error" variant="tonal" density="compact" class="mt-3">{{ error }}</v-alert>
      </v-card-text>
      <v-card-actions>
        <v-spacer />
        <v-btn variant="text" @click="emit('update:modelValue', false)">取消</v-btn>
        <v-btn color="primary" :loading="busy" :disabled="!pluginId" @click="submit">安装</v-btn>
      </v-card-actions>
    </v-card>
  </v-dialog>
</template>

<script lang="ts" setup>
import { ref } from 'vue'
import pluginApi from '../api/plugin'

defineProps<{ modelValue: boolean }>()
const emit = defineEmits<{ 'update:modelValue': [boolean]; saved: [] }>()

const pluginId = ref('')
const mode = ref<'url' | 'path'>('url')
const source = ref('')
const busy = ref(false)
const error = ref('')

async function submit() {
  busy.value = true
  error.value = ''
  try {
    const payload: any = {}
    if (source.value.trim()) payload[mode.value] = source.value.trim()
    await pluginApi.install(pluginId.value.trim(), payload)
    emit('saved')
    emit('update:modelValue', false)
    pluginId.value = ''
    source.value = ''
  } catch (e: any) {
    error.value = e?.message || String(e)
  } finally {
    busy.value = false
  }
}
</script>

<style scoped>
.dlg-title { display: flex; align-items: center; font-size: 15px; font-weight: 600; padding: 14px 18px; }
.hint { margin-top: 10px; font-size: 11px; color: rgba(255, 255, 255, 0.45); line-height: 1.6; }
</style>
