<template>
  <v-card class="plugin-card" :class="{ inactive: !plugin.state }" variant="flat" rounded="lg">
    <div class="card-head">
      <v-avatar size="42" rounded="lg" class="plug-icon">
        <v-icon size="24" :color="!plugin.state ? 'grey' : 'primary'">{{ icon }}</v-icon>
      </v-avatar>
      <div class="head-meta">
        <div class="head-title">
          <span class="plug-name">{{ plugin.plugin_name || plugin.id }}</span>
          <v-chip size="x-small" variant="tonal" color="info" class="ml-1">v{{ plugin.plugin_version || '0.0' }}</v-chip>
          <v-chip v-if="plugin.builtin" size="x-small" variant="tonal" class="ml-1">内置</v-chip>
          <v-chip v-else size="x-small" variant="tonal" color="secondary" class="ml-1">用户</v-chip>
        </div>
        <div class="head-sub">
          <v-icon size="10" :color="plugin.state ? 'success' : 'grey'">mdi-circle</v-icon>
          <span>{{ plugin.state ? '已启用' : '已停用' }}</span>
          <span class="dot">·</span>
          <span>{{ plugin.plugin_author || '未知作者' }}</span>
          <span v-if="actionCount" class="dot">·</span>
          <span v-if="actionCount">{{ actionCount }} 个动作</span>
          <span v-if="plugin.has_page" class="dot">·</span>
          <span v-if="plugin.has_page">独立页面</span>
        </div>
      </div>
      <v-switch
        :model-value="Boolean(plugin.state)"
        color="success"
        density="compact"
        hide-details
        inset
        class="state-switch"
        :loading="busy"
        @update:model-value="(v: any) => emit('toggle', Boolean(v))"
      />
    </div>
    <v-card-text class="plug-desc">{{ plugin.plugin_desc || '暂无描述' }}</v-card-text>
    <v-divider class="opacity-10" />
    <v-card-actions class="card-ops">
      <v-btn size="small" variant="text" prepend-icon="mdi-cog-outline" @click="emit('config')">配置</v-btn>
      <v-btn size="small" variant="text" prepend-icon="mdi-information-outline" @click="emit('detail')">详情</v-btn>
      <v-btn v-if="plugin.has_page" size="small" variant="text" prepend-icon="mdi-monitor-dashboard" @click="emit('page')">页面</v-btn>
      <v-menu v-if="actions.length" location="top">
        <template #activator="{ props: menuProps }">
          <v-btn size="small" variant="text" prepend-icon="mdi-flash-outline" v-bind="menuProps">执行动作</v-btn>
        </template>
        <v-list density="compact">
          <v-list-item
            v-for="item in actions"
            :key="item.action_id || item.id"
            :title="item.name || item.action_id"
            :subtitle="item.desc || undefined"
            @click="emit('invoke', item)"
          />
        </v-list>
      </v-menu>
      <v-spacer />
      <v-btn
        v-if="!plugin.builtin"
        size="small"
        variant="text"
        color="error"
        prepend-icon="mdi-delete-outline"
        @click="emit('remove')"
      >卸载</v-btn>
    </v-card-actions>
  </v-card>
</template>

<script lang="ts" setup>
import { computed } from 'vue'
import type { Plugin, PluginAction } from '../api/types'

const props = defineProps<{ plugin: Plugin; busy?: boolean }>()
const emit = defineEmits<{
  toggle: [boolean]
  config: []
  detail: []
  page: []
  remove: []
  invoke: [PluginAction]
}>()

const actions = computed<PluginAction[]>(() => (props.plugin.actions || []) as PluginAction[])
const actionCount = computed(() => actions.value.length)

const ICONS: Record<string, string> = {
  movie_ext_core: 'mdi-movie-search-outline',
  notify_local: 'mdi-bell-outline',
  rss_watcher: 'mdi-rss',
}
const icon = computed(() => ICONS[props.plugin.id] || 'mdi-puzzle-outline')
</script>

<style scoped>
.plugin-card {
  background: #1b1b1d;
  border: 1px solid rgba(255, 255, 255, 0.07);
  height: 100%;
  display: flex;
  flex-direction: column;
  transition: border-color 0.15s ease, transform 0.15s ease;
}
.plugin-card:hover { border-color: rgba(91, 141, 239, 0.45); transform: translateY(-1px); }
.plugin-card.inactive { opacity: 0.78; }
.card-head { display: flex; align-items: center; gap: 12px; padding: 14px 14px 0; }
.plug-icon { background: rgba(91, 141, 239, 0.12); }
.head-meta { flex: 1; min-width: 0; }
.head-title { display: flex; align-items: center; flex-wrap: wrap; gap: 2px; }
.plug-name { font-size: 14px; font-weight: 600; }
.head-sub {
  display: flex; align-items: center; gap: 4px; flex-wrap: wrap;
  margin-top: 4px; font-size: 11px; color: rgba(255, 255, 255, 0.5);
}
.dot { opacity: 0.4; }
.state-switch { flex: 0 0 auto; }
.plug-desc {
  font-size: 12px; line-height: 1.6; color: rgba(255, 255, 255, 0.62);
  padding: 8px 14px 12px; min-height: 54px; flex: 1;
}
.card-ops { padding: 4px 8px 8px; }
</style>
