<template>
  <v-app>
    <v-navigation-drawer permanent width="208" class="mp-drawer" color="surface">
      <div class="brand">
        <v-icon color="primary" size="28">mdi-movie-open-play</v-icon>
        <div class="brand-text">
          <div class="brand-title">movie-ext</div>
          <div class="brand-sub">插件与工作流</div>
        </div>
      </div>
      <v-divider class="my-2" />
      <v-list nav density="compact" class="px-2">
        <v-list-item
          v-for="item in nav"
          :key="item.to"
          :to="item.to"
          :prepend-icon="item.icon"
          :title="item.title"
          rounded="lg"
          color="primary"
          class="nav-item"
        />
      </v-list>
      <template #append>
        <div class="drawer-foot">
          <div>UI 基线：MoviePilot-Frontend v3</div>
          <div>running on movie-ext</div>
        </div>
      </template>
    </v-navigation-drawer>
    <v-main class="mp-main">
      <router-view />
    </v-main>
  </v-app>
</template>

<script lang="ts" setup>
const nav = [
  { to: '/plugin', title: '插件管理', icon: 'mdi-puzzle-outline' },
  { to: '/workflow', title: '工作流', icon: 'mdi-source-branch' },
]
</script>

<style>
html, body, #app { height: 100%; }
body { background: #121212; }
.mp-drawer { border-right: 1px solid rgba(255, 255, 255, 0.06); }
.mp-main { background: #121212; }
.brand { display: flex; align-items: center; gap: 10px; padding: 18px 16px 10px; }
.brand-text { line-height: 1.2; }
.brand-title { font-size: 15px; font-weight: 600; letter-spacing: 0.4px; }
.brand-sub { font-size: 11px; color: rgba(255, 255, 255, 0.55); }
.nav-item { margin-bottom: 2px; }
.drawer-foot {
  padding: 12px 16px 18px;
  font-size: 10px;
  line-height: 1.6;
  color: rgba(255, 255, 255, 0.35);
}
.page { padding: 20px 24px 32px; }
.page-head { display: flex; align-items: flex-end; gap: 12px; margin-bottom: 14px; }
.page-title { font-size: 20px; font-weight: 600; }
.page-sub { font-size: 12px; color: rgba(255, 255, 255, 0.55); }
.toolbar {
  display: flex; align-items: center; gap: 10px; flex-wrap: wrap;
  padding: 10px 12px; margin-bottom: 14px;
  background: #1b1b1d; border: 1px solid rgba(255, 255, 255, 0.06); border-radius: 12px;
}
.stat-strip { display: flex; gap: 10px; flex-wrap: wrap; margin-bottom: 14px; }
.stat-box {
  min-width: 104px; padding: 10px 14px; border-radius: 12px;
  background: #1b1b1d; border: 1px solid rgba(255, 255, 255, 0.06);
}
.stat-value { font-size: 20px; font-weight: 600; line-height: 1.1; }
.stat-label { font-size: 11px; color: rgba(255, 255, 255, 0.5); margin-top: 2px; }
.empty {
  padding: 48px 12px; text-align: center; color: rgba(255, 255, 255, 0.4); font-size: 13px;
}
.mono { font-family: 'JetBrains Mono', Consolas, monospace; font-size: 12px; }
</style>
