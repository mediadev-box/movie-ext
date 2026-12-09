<template>
  <div class="dyn-form">
    <div v-if="!fields.length" class="empty">该对象未声明可配置项</div>
    <div v-for="field in fields" :key="field.id" class="dyn-row">
      <v-switch
        v-if="field.type === 'switch'"
        :model-value="Boolean(model[field.id])"
        :label="field.title || field.id"
        color="success"
        density="compact"
        hide-details
        class="mt-1"
        @update:model-value="(v: any) => update(field, v)"
      />
      <v-select
        v-else-if="field.type === 'select'"
        :model-value="model[field.id]"
        :items="normalizeOptions(field)"
        item-title="title"
        item-value="value"
        :label="field.title || field.id"
        :hint="field.tooltip || undefined"
        persistent-hint
        density="compact"
        variant="outlined"
        clearable
        @update:model-value="(v: any) => update(field, v)"
      />
      <v-textarea
        v-else-if="field.type === 'textarea'"
        :model-value="model[field.id]"
        :label="field.title || field.id"
        :placeholder="field.placeholder || undefined"
        :hint="field.tooltip || undefined"
        persistent-hint
        rows="3"
        auto-grow
        density="compact"
        variant="outlined"
        @update:model-value="(v: any) => update(field, v)"
      />
      <v-text-field
        v-else
        :model-value="model[field.id]"
        :label="field.title || field.id"
        :placeholder="field.placeholder || undefined"
        :hint="field.tooltip || undefined"
        :type="field.type === 'number' ? 'number' : field.type === 'password' ? 'password' : 'text'"
        :persistent-hint="Boolean(field.tooltip)"
        density="compact"
        variant="outlined"
        hide-details="auto"
        @update:model-value="(v: any) => update(field, v)"
      />
    </div>
  </div>
</template>

<script lang="ts" setup>
import type { FormField } from '../api/types'

const props = defineProps<{
  fields: FormField[]
  modelValue: Record<string, any>
}>()

const emit = defineEmits<{ 'update:modelValue': [Record<string, any>] }>()
const model = props.modelValue

function normalizeOptions(field: FormField) {
  const opts = (field.options || []) as any[]
  return opts.map((o: any) =>
    typeof o === 'string' ? { title: o, value: o } : { title: o.title ?? String(o.value), value: o.value ?? o.title },
  )
}

function update(field: FormField, value: any) {
  const next = { ...props.modelValue }
  if (value === null || value === undefined || value === '') {
    delete next[field.id]
  } else if (field.type === 'number') {
    const n = Number(value)
    if (Number.isNaN(n)) delete next[field.id]
    else next[field.id] = n
  } else {
    next[field.id] = value
  }
  emit('update:modelValue', next)
}
</script>

<style scoped>
.dyn-row { margin-bottom: 10px; }
</style>
