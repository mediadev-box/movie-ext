<template>
  <v-dialog :model-value="modelValue" max-width="1000" @update:model-value="(v: any) => emit('update:modelValue', v)">
    <v-card color="surface" rounded="lg">
      <v-card-title class="dlg-title">
        <v-icon size="18" color="primary" class="mr-2">mdi-monitor-dashboard</v-icon>
        插件页面 · {{ name }}
        <v-spacer />
        <v-btn icon size="small" variant="text" @click="emit('update:modelValue', false)">
          <v-icon>mdi-close</v-icon>
        </v-btn>
      </v-card-title>
      <v-divider class="opacity-10" />
      <iframe v-if="modelValue && url" :src="url" class="plug-frame" />
    </v-card>
  </v-dialog>
</template>

<script lang="ts" setup>
import { computed } from 'vue'
import { pluginPageUrl } from '../api/plugin'
import type { Plugin } from '../api/types'

const props = defineProps<{ modelValue: boolean; plugin: Plugin | null }>()
const emit = defineEmits<{ 'update:modelValue': [boolean] }>()

const name = computed(() => props.plugin?.plugin_name || props.plugin?.id || '')
const url = computed(() => (props.plugin ? pluginPageUrl(props.plugin.id) : ''))
</script>

<style scoped>
.dlg-title { display: flex; align-items: center; font-size: 15px; font-weight: 600; padding: 12px 14px 12px 18px; }
.plug-frame { width: 100%; height: 68vh; border: 0; display: block; border-radius: 0 0 12px 12px; background: #121212; }
</style>
