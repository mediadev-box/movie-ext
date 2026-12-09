#!/usr/bin/env python3
"""飞牛影视·在线扩展 管理台（单文件 HTML，无外部依赖）。

布局对齐 fnmusic-ext 管理台：桌面左侧导航 + 移动端底部导航，多页卡片。
完整版专属区块用可剥离标记包裹，公开构建会被打包脚本整块移除。
"""

ADMIN_HTML = r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover"/>
<title>影视扩展 管理台</title>
<style>
/* ============================================================
   影视扩展 管理台 · 设计系统
   设计语言：shadcn/ui（中性灰阶 / 圆角阶梯 / 1px 细边框 / 克制阴影 / 统一间距刻度）
   布局骨架：tabler（左侧栏 + 内容区 + 顶栏）
   主题：白底为默认，[data-theme="dark"] 可切换
   ============================================================ */

/* ---------- 1. 设计令牌 ---------- */
:root{
  color-scheme: light;

  /* 表面与文本 */
  --bg:#ffffff;                 /* 页面底色 */
  --panel:#ffffff;              /* 卡片/弹层 */
  --sidebar:#fafafa;            /* 侧栏 */
  --raised:#f4f4f4;             /* 内嵌块 / 次级容器 */
  --subtle:#fafafa;             /* 极浅填充 */
  --hover:#f4f4f4;              /* 悬停填充 */
  --fg:#090909;                 /* 主文本 */
  --fg-secondary:#404040;       /* 次文本 */
  --muted-fg:#727272;           /* 弱文本 */
  --faint:#a2a2a2;              /* 更弱文本 */

  /* 描边 */
  --border:#e4e4e4;             /* 常规边框 */
  --border-strong:#d4d4d4;      /* 输入/强调边框 */
  --border-soft:#f0f0f0;        /* 分隔线 */

  /* 品牌与交互 */
  --primary:#181818;
  --primary-fg:#fafafa;
  --primary-hover:#272727;
  --accent:#606060;             /* 链接 / 选中态 / 焦点 */
  --accent-soft:rgba(96,96,96,.08);
  --accent-border:rgba(96,96,96,.24);
  --ring:rgba(24,24,24,.12);
  --focus:rgba(96,96,96,.35);

  /* 语义状态 */
  --ok:#646464;
  --ok-soft:rgba(100,100,100,.10);
  --ok-border:rgba(100,100,100,.22);
  --warn:#626262;
  --warn-soft:rgba(98,98,98,.10);
  --warn-border:rgba(98,98,98,.22);
  --err:#4d4d4d;
  --err-soft:rgba(77,77,77,.09);
  --err-border:rgba(77,77,77,.22);
  --danger:var(--err);
  /* 兼容既有 JS 内联样式与脚本引用的旧变量名（零改动承接） */
  --line:var(--border);
  --muted:var(--muted-fg);

  /* 代码块 */
  --code-bg:#181818;
  --code-fg:#e4e4e4;

  /* 圆角阶梯 */
  --r-xs:6px;
  --r-sm:8px;
  --r-md:10px;
  --r-lg:12px;
  --r-xl:16px;
  --radius:var(--r-lg);

  /* 间距刻度（4 的倍数） */
  --s1:4px;--s2:8px;--s3:12px;--s4:16px;--s5:20px;--s6:24px;--s7:32px;--s8:40px;--s9:48px;

  /* 阴影（克制） */
  --shadow-xs:0 1px 2px rgba(9,9,9,.04);
  --shadow-sm:0 1px 3px rgba(9,9,9,.06),0 1px 2px rgba(9,9,9,.04);
  --shadow-md:0 4px 12px rgba(9,9,9,.08);
  --shadow-lg:0 16px 40px rgba(9,9,9,.14);
  --shadow:var(--shadow-xs);
  --shadow-hover:var(--shadow-xs);

  --ease:cubic-bezier(.22,1,.36,1);
  --sidebar-w:256px;
  --topbar-h:56px;
}

[data-theme="dark"]{
  color-scheme: dark;
  --bg:#0a0a0a;
  --panel:#111111;
  --sidebar:#0d0d0d;
  --raised:#1a1a1a;
  --subtle:#141414;
  --hover:#1e1e1e;
  --fg:#fafafa;
  --fg-secondary:#d4d4d4;
  --muted-fg:#a2a2a2;
  --faint:#727272;
  --border:#262626;
  --border-strong:#404040;
  --border-soft:#1c1c1c;
  --primary:#fafafa;
  --primary-fg:#181818;
  --primary-hover:#e4e4e4;
  --accent:#9c9c9c;
  --accent-soft:rgba(156,156,156,.14);
  --accent-border:rgba(156,156,156,.32);
  --ring:rgba(250,250,250,.14);
  --focus:rgba(156,156,156,.45);
  --ok:#b8b8b8;
  --ok-soft:rgba(184,184,184,.14);
  --ok-border:rgba(184,184,184,.26);
  --warn:#c1c1c1;
  --warn-soft:rgba(193,193,193,.14);
  --warn-border:rgba(193,193,193,.26);
  --err:#8e8e8e;
  --err-soft:rgba(142,142,142,.14);
  --err-border:rgba(142,142,142,.26);
  --code-bg:#000000;
  --code-fg:#d4d4d4;
  --shadow-xs:0 1px 2px rgba(0,0,0,.4);
  --shadow-sm:0 1px 3px rgba(0,0,0,.5),0 1px 2px rgba(0,0,0,.4);
  --shadow-md:0 4px 14px rgba(0,0,0,.5);
  --shadow-lg:0 18px 44px rgba(0,0,0,.6);
}

/* ---------- 2. 基础重置 ---------- */
*{box-sizing:border-box}
html,body{margin:0;padding:0}
html{background:var(--bg)}
body{background:var(--bg);color:var(--fg);
  font:14px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei","Noto Sans CJK SC","WenQuanYi Zen Hei",sans-serif;
  -webkit-font-smoothing:antialiased;text-rendering:optimizeLegibility;
  transition:background-color 200ms var(--ease),color 200ms var(--ease)}
button,input,textarea,select{font:inherit;color:inherit}
button:focus-visible,a:focus-visible,input:focus-visible,textarea:focus-visible,select:focus-visible,summary:focus-visible{
  outline:2px solid var(--focus);outline-offset:2px}
a{color:var(--accent);text-decoration:none}
a:hover{text-decoration:underline;text-underline-offset:2px}
::selection{background:var(--accent-soft)}
svg.icon{width:16px;height:16px;fill:none;stroke:currentColor;stroke-width:1.6;stroke-linecap:round;stroke-linejoin:round;flex:none;vertical-align:middle}
.layout{display:flex;min-height:100vh;min-height:100dvh}

/* ---------- 3. 侧栏（tabler 骨架） ---------- */
.sidebar{width:var(--sidebar-w);flex:none;background:var(--sidebar);border-right:1px solid var(--border);
  display:flex;flex-direction:column;position:sticky;top:0;height:100vh;height:100dvh;padding:var(--s4) var(--s3) var(--s3)}
.brand{display:flex;align-items:center;gap:10px;padding:var(--s1) var(--s2) var(--s5);flex:none}
.brand-mark{width:32px;height:32px;border:1px solid var(--border);border-radius:var(--r-sm);flex:none;
  display:grid;place-items:center;background:var(--panel);color:var(--fg);box-shadow:var(--shadow-xs)}
.brand-mark svg.icon{width:18px;height:18px}
.brand-name{font-size:14px;font-weight:600;letter-spacing:-.01em;line-height:1.3}
.brand-sub{font-size:12px;color:var(--muted-fg);margin-top:2px}

.nav{display:flex;flex-direction:column;gap:2px;overflow-y:auto;flex:1;min-height:0;padding-bottom:var(--s2);
  scrollbar-width:thin}
.nav-group-label{font-size:11px;font-weight:600;letter-spacing:.06em;text-transform:uppercase;color:var(--faint);
  padding:var(--s4) var(--s2) var(--s1)}
.nav-item{position:relative;display:flex;align-items:center;gap:10px;width:100%;text-align:left;border:0;
  background:transparent;color:var(--fg-secondary);font-size:13px;font-weight:500;line-height:1.4;
  padding:9px 10px;border-radius:var(--r-sm);cursor:pointer;
  transition:background-color 140ms var(--ease),color 140ms var(--ease)}
.nav-item svg.icon{width:17px;height:17px;color:var(--muted-fg);transition:color 140ms var(--ease)}
.nav-item:hover{background:var(--hover);color:var(--fg)}
.nav-item:hover svg.icon{color:var(--fg-secondary)}
.nav-item.active{background:var(--raised);color:var(--fg);font-weight:600}
.nav-item.active svg.icon{color:var(--accent)}
.nav-item.active::before{content:"";position:absolute;left:0;top:50%;transform:translateY(-50%);
  width:2px;height:16px;border-radius:0 2px 2px 0;background:var(--accent)}
.sidebar-foot{margin-top:auto;flex:none;padding:var(--s3) var(--s2) var(--s1);border-top:1px solid var(--border);
  font-size:12px;color:var(--muted-fg);display:flex;flex-direction:column;gap:6px}
.version{font-size:11px;color:var(--faint);font-variant-numeric:tabular-nums}

/* ---------- 4. 顶栏 ---------- */
.main{flex:1;min-width:0;display:flex;flex-direction:column}
.topbar{height:var(--topbar-h);flex:none;padding:0 var(--s7);border-bottom:1px solid var(--border);
  display:flex;align-items:center;justify-content:space-between;gap:var(--s4);
  position:sticky;top:0;z-index:30;background:color-mix(in srgb,var(--bg) 88%,transparent);
  backdrop-filter:saturate(180%) blur(8px)}
.breadcrumb{display:flex;align-items:center;gap:8px;color:var(--muted-fg);font-size:13px;min-width:0}
.breadcrumb span{color:var(--faint)}
.breadcrumb strong{color:var(--fg);font-weight:600;font-size:13px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.topbar-right{display:flex;align-items:center;gap:var(--s3)}
.local-label{display:flex;align-items:center;gap:6px;color:var(--muted-fg);font-size:12px;
  padding:5px 10px;border:1px solid var(--border);border-radius:999px;background:var(--panel);white-space:nowrap}
.local-label svg.icon{width:14px;height:14px}
.theme-toggle{display:inline-flex;align-items:center;gap:6px;height:32px;padding:0 10px;border:1px solid var(--border);
  background:var(--panel);color:var(--fg-secondary);border-radius:var(--r-sm);font-size:12px;cursor:pointer;
  transition:background-color 140ms var(--ease),color 140ms var(--ease),border-color 140ms var(--ease)}
.theme-toggle:hover{background:var(--hover);color:var(--fg);border-color:var(--border-strong)}
.theme-toggle svg.icon{width:15px;height:15px}
.mobile-brand{display:none;align-items:center;gap:8px;font-size:14px;font-weight:600;color:var(--fg)}
.mobile-brand .brand-mark{width:28px;height:28px;border-radius:var(--r-xs)}
.mobile-brand .brand-mark svg.icon{width:16px;height:16px}

/* ---------- 5. 内容区与页面 ---------- */
.content{flex:1;width:100%;max-width:1320px;margin:0 auto;padding:var(--s7) var(--s7) var(--s9)}
.page{display:none}
.page.active{display:block;animation:pageIn 240ms var(--ease)}
@keyframes pageIn{from{opacity:0;transform:translateY(6px)}to{opacity:1;transform:none}}
.page-head{display:flex;align-items:flex-start;justify-content:space-between;gap:var(--s6);margin-bottom:var(--s6)}
h2.page-title{margin:0;font-size:24px;line-height:1.25;font-weight:600;letter-spacing:-.02em;color:var(--fg)}
.page-desc{color:var(--muted-fg);font-size:13px;margin:6px 0 var(--s6);max-width:76ch}
.page-head .page-desc{margin-bottom:0}
.page-meta{color:var(--faint);font-size:12px;white-space:nowrap;font-variant-numeric:tabular-nums;
  padding:4px 10px;border:1px solid var(--border);border-radius:999px;background:var(--panel)}

/* ---------- 6. 卡片与排版基元 ---------- */
.card{background:var(--panel);border:1px solid var(--border);border-radius:var(--r-lg);padding:var(--s5) var(--s5);
  margin-bottom:var(--s4);box-shadow:var(--shadow-xs)}
.card-title{font-size:14px;font-weight:600;line-height:1.4;color:var(--fg);margin-bottom:4px;
  display:flex;align-items:center;gap:8px;flex-wrap:wrap;letter-spacing:-.01em}
.card-sub{color:var(--muted-fg);font-size:12px;line-height:1.6;margin:4px 0 var(--s4)}
.hint{color:var(--muted-fg);font-size:12px;margin:8px 0}
.muted{color:var(--muted-fg)}
.sm{font-size:12px}
.mono{font-family:ui-monospace,"SFMono-Regular",Menlo,Consolas,monospace;font-size:12px;letter-spacing:-.01em}
.stack{display:flex;flex-direction:column;gap:8px}
.row{display:flex;flex-wrap:wrap;gap:var(--s3);align-items:center}
.mt{margin-top:var(--s3)}

/* ---------- 7. 表单控件 ---------- */
input[type=text],input[type=number],input[type=password],input[type=url],textarea,select{
  background:var(--panel);border:1px solid var(--border-strong);border-radius:var(--r-sm);color:var(--fg);
  padding:8px 11px;min-height:36px;width:100%;min-width:0;font-size:13px;
  transition:border-color 140ms var(--ease),box-shadow 140ms var(--ease),background-color 140ms var(--ease)}
input[type=number]{width:auto}
textarea{resize:vertical;font-family:ui-monospace,"SFMono-Regular",Menlo,Consolas,monospace;font-size:12px;line-height:1.6}
input::placeholder,textarea::placeholder{color:var(--faint)}
input:hover,textarea:hover,select:hover{border-color:var(--muted-fg)}
input:focus,textarea:focus,select:focus{outline:none;border-color:var(--accent);box-shadow:0 0 0 3px var(--ring)}
input:disabled,textarea:disabled,select:disabled{background:var(--raised);color:var(--muted-fg);cursor:not-allowed;opacity:.8}
input[type=checkbox]{accent-color:var(--accent);width:16px;height:16px}
select{appearance:none;background-image:#141414;
  background-position:calc(100% - 16px) 50%,calc(100% - 11px) 50%;background-size:5px 5px,5px 5px;background-repeat:no-repeat;padding-right:30px}
.field{display:block;margin:var(--s3) 0}
label.field>span{display:block;color:var(--fg-secondary);font-size:12px;font-weight:500;margin-bottom:5px}
.switch-row{display:flex;align-items:flex-start;gap:10px;padding:10px 0;cursor:pointer}
.switch-row+.switch-row{border-top:1px solid var(--border-soft)}
.switch-row input{width:16px;height:16px;margin-top:3px;flex:none}
.switch-row>span{font-size:13px;color:var(--fg);line-height:1.5}
.switch-row .sub{display:block;font-size:12px;color:var(--muted-fg);margin-top:3px;line-height:1.55}

/* ---------- 8. 按钮 ---------- */
.btn,main button,.main button,.modal button{
  display:inline-flex;align-items:center;justify-content:center;gap:6px;border:1px solid var(--border-strong);
  background:var(--panel);color:var(--fg-secondary);border-radius:var(--r-sm);padding:0 13px;min-height:34px;cursor:pointer;
  font-family:inherit;font-size:13px;font-weight:500;line-height:1.2;white-space:nowrap;user-select:none;
  transition:background-color 140ms var(--ease),border-color 140ms var(--ease),color 140ms var(--ease),transform 100ms var(--ease)}
.btn:hover,main button:hover,.main button:hover,.modal button:hover{background:var(--hover);color:var(--fg);border-color:var(--muted-fg)}
.btn:active,main button:active,.main button:active,.modal button:active{transform:translateY(.5px)}
.btn.primary,button.primary{background:var(--primary);border-color:var(--primary);color:var(--primary-fg)}
.btn.primary:hover,button.primary:hover{background:var(--primary-hover);border-color:var(--primary-hover);color:var(--primary-fg)}
.btn.success,button.success{background:var(--ok);border-color:var(--ok);color:#ffffff}
[data-theme="dark"] .btn.success,[data-theme="dark"] button.success{color:#101010}
.btn.success:hover,button.success:hover{filter:brightness(.95);color:#ffffff}
.btn.danger,button.danger{background:var(--panel);border-color:var(--err-border);color:var(--err)}
.btn.danger:hover,button.danger:hover{background:var(--err-soft);border-color:var(--err);color:var(--err)}
.btn.warn,button.warn{background:var(--panel);border-color:var(--warn-border);color:var(--warn)}
.btn.warn:hover,button.warn:hover{background:var(--warn-soft);border-color:var(--warn);color:var(--warn)}
.btn.ghost,button.ghost{border-color:transparent;color:var(--muted-fg);background:transparent}
.btn.ghost:hover,button.ghost:hover{border-color:var(--border);color:var(--fg);background:var(--hover)}
.small,.btn.small{padding:0 10px;font-size:12px;min-height:28px;border-radius:var(--r-xs)}
.btn:disabled,button:disabled{opacity:.5;cursor:not-allowed;background:var(--raised);color:var(--muted-fg);border-color:var(--border);transform:none}
button.primary:disabled{background:var(--primary);color:var(--primary-fg);opacity:.45}
.btn-row{display:flex;gap:var(--s2);align-items:center;margin:var(--s3) 0;flex-wrap:wrap}
label.btn,label.btn-sm{display:inline-flex;align-items:center;justify-content:center;gap:6px;border:1px solid var(--border-strong);
  background:var(--panel);color:var(--fg-secondary);border-radius:var(--r-sm);padding:0 13px;min-height:34px;font-size:13px;
  font-weight:500;cursor:pointer;white-space:nowrap;font-family:inherit;
  transition:background-color 140ms var(--ease),border-color 140ms var(--ease),color 140ms var(--ease)}
label.btn-sm{padding:0 10px;min-height:28px;font-size:12px;border-radius:var(--r-xs)}
label.btn:hover,label.btn-sm:hover{background:var(--hover);color:var(--fg);border-color:var(--muted-fg)}
.seg{display:inline-flex;border:1px solid var(--border);border-radius:var(--r-sm);overflow:hidden;background:var(--raised);flex-wrap:wrap;max-width:100%}
.seg button{border:0!important;background:transparent!important;padding:0 14px;height:32px;min-height:32px;font-size:12px;
  color:var(--muted-fg)!important;border-radius:0!important;box-shadow:none!important}
.seg button:hover{background:transparent!important;color:var(--fg)!important}
.seg button.active{background:var(--panel)!important;color:var(--fg)!important;font-weight:600;box-shadow:0 0 0 1px var(--border),var(--shadow-xs)!important}
.del{color:var(--err);background:transparent;border:0;cursor:pointer;font-size:12px;padding:4px 6px;min-height:0;border-radius:var(--r-xs)}
.del:hover{background:var(--err-soft)!important;color:var(--err)!important}

/* ---------- 9. 徽标 / 状态 ---------- */
.badge{font-size:11px;padding:1px 7px;border-radius:var(--r-xs);background:var(--raised);color:var(--muted-fg);
  font-weight:500;font-variant-numeric:tabular-nums;border:1px solid var(--border)}
.dot{display:inline-flex;align-items:center;gap:7px;font-size:12px;color:var(--muted-fg)}
.dot::before{content:"";width:6px;height:6px;border-radius:50%;background:var(--faint);flex:none}
.dot.ok::before{background:var(--ok);box-shadow:0 0 0 3px var(--ok-soft)}
.dot.bad::before{background:var(--err);box-shadow:0 0 0 3px var(--err-soft)}
.dot.wait::before{background:var(--warn);box-shadow:0 0 0 3px var(--warn-soft)}
.pill,.hg-pill{display:inline-flex;align-items:center;gap:5px;font-size:11px;font-weight:500;padding:2px 8px;
  border-radius:999px;white-space:nowrap;border:1px solid var(--border);background:var(--raised);color:var(--muted-fg);
  font-variant-numeric:tabular-nums;margin-right:6px}
.pill.on,.hg-pill.on{color:var(--ok);background:var(--ok-soft);border-color:var(--ok-border)}
.pill.off,.hg-pill.off{color:var(--muted-fg);background:var(--raised);border-color:var(--border)}
.pill.warn,.hg-pill.warn{color:var(--warn);background:var(--warn-soft);border-color:var(--warn-border)}
.hg-pill:last-child{margin-right:0}
.chip{display:inline-flex;align-items:center;gap:2px;background:var(--raised);border:1px solid var(--border);
  color:var(--fg-secondary);border-radius:var(--r-xs);padding:2px 4px 2px 8px;font-size:12px;margin:2px}
.chip b{cursor:pointer;font-weight:500;color:var(--faint);padding:0 4px;border-radius:4px}
.chip b:hover{color:var(--err);background:var(--err-soft)}
.tag,.hg-tag{display:inline-flex;align-items:center;font-size:11px;font-weight:500;color:var(--muted-fg);
  background:var(--raised);border:1px solid var(--border);border-radius:999px;padding:1px 8px;margin-left:6px;vertical-align:1px}
.tag.amber,.tag.warn,.hg-tag.warn{color:var(--warn);background:var(--warn-soft);border-color:var(--warn-border)}
.tag.off,.hg-tag.off{color:var(--muted-fg);background:var(--raised);border-color:var(--border)}
.tag.on,.hg-tag.on{color:var(--ok);background:var(--ok-soft);border-color:var(--ok-border)}
.st{font-size:12px;white-space:nowrap}.st.ok{color:var(--ok)}.st.bad{color:var(--err)}.st.wait{color:var(--muted-fg)}
.status-code{font:600 12px/1.4 ui-monospace,"SFMono-Regular",Consolas,monospace}
.status-code.ok{color:var(--ok)}.status-code.bad{color:var(--err)}
.subgrp{border:1px solid var(--border);border-radius:var(--r-md);padding:var(--s3);margin:var(--s3) 0;background:var(--subtle)}
.subgrp-t{font-size:12px;font-weight:600;margin-bottom:6px;color:var(--fg-secondary)}
.subrow{display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;font-size:12px;padding:4px 0;
  color:var(--fg-secondary)}
.subrow>span{min-width:0;overflow-wrap:anywhere}
.subrow.ok span:first-child{color:var(--ok)}
.subrow.muted{color:var(--muted-fg)}
.subgrp.android-dep{border-style:dashed;background:transparent}
.subgrp.android-dep .subgrp-t,.subrow.android-dep{color:var(--faint)}
.subrow.android-dep{opacity:.7}
tr.android-dep{background:var(--subtle);opacity:.7}

/* ---------- 10. 概览页 ---------- */
.capability{display:grid;grid-template-columns:minmax(240px,1fr) minmax(440px,1.6fr);gap:var(--s6);align-items:center}
.eyebrow{margin:0 0 6px;color:var(--faint);font-size:11px;font-weight:600;letter-spacing:.08em;text-transform:uppercase}
.capability h2{margin:0;font-size:16px;line-height:1.35;font-weight:600;letter-spacing:-.01em}
.capability p{margin:6px 0 0;color:var(--muted-fg);font-size:12px;line-height:1.6;max-width:56ch}
.capability-list{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:var(--s3)}
.capability-item{padding:10px 12px;border:1px solid var(--border);border-radius:var(--r-md);background:var(--subtle);min-width:0}
.capability-item strong{display:block;font-size:12px;font-weight:600;color:var(--fg)}
.capability-item span{display:block;margin-top:3px;color:var(--muted-fg);font-size:11px;white-space:nowrap}
.overview-grid{display:grid;grid-template-columns:minmax(0,1fr) 320px;gap:var(--s4);align-items:stretch;margin-bottom:var(--s4)}
.diagnostic{padding:var(--s5);min-width:0;margin-bottom:0}
.card-head{display:flex;align-items:flex-start;justify-content:space-between;gap:var(--s4)}
.live-label{display:inline-flex;align-items:center;margin-left:8px;color:var(--ok);font-size:11px;font-weight:500}
.card-actions{display:flex;align-items:center;gap:4px;flex:none}
.icon-action{display:inline-flex;align-items:center;gap:6px;min-height:30px;padding:0 9px;color:var(--muted-fg);font-size:12px;
  text-decoration:none;border-radius:var(--r-xs);border:1px solid transparent;
  transition:background-color 140ms var(--ease),color 140ms var(--ease),border-color 140ms var(--ease)}
.icon-action:hover{background:var(--hover);color:var(--fg);border-color:var(--border);text-decoration:none}
.icon-action svg.icon{width:14px;height:14px}
.now-playing{margin-top:var(--s4);padding:var(--s4);border:1px solid var(--border);border-radius:var(--r-md);background:var(--subtle)}
.now-top{display:flex;align-items:flex-start;justify-content:space-between;gap:var(--s4)}
.now-label{color:var(--muted-fg);font-size:11px;font-weight:500}
.now-title{margin:4px 0 0;font-size:18px;line-height:1.3;font-weight:600;letter-spacing:-.01em;color:var(--fg)}
.now-meta{margin-top:5px;color:var(--muted-fg);font-size:12px}
.response{text-align:right;font-variant-numeric:tabular-nums;flex:none}
.response strong{display:block;color:var(--fg);font:600 24px/1.1 ui-monospace,"SFMono-Regular",Consolas,monospace}
.response span{display:block;margin-top:3px;color:var(--faint);font-size:11px}
.playback-chain{display:grid;grid-template-columns:repeat(5,1fr);margin-top:var(--s5)}
.chain-step{position:relative;text-align:center;color:var(--faint);font-size:11px;line-height:1.4}
.chain-step::before{content:"";position:absolute;left:0;right:0;top:4px;height:1px;background:var(--border)}
.chain-step:first-child::before{left:50%}.chain-step:last-child::before{right:50%}
.chain-dot{position:relative;z-index:1;display:block;width:9px;height:9px;margin:0 auto 8px;border-radius:50%;
  background:var(--border-strong);box-shadow:0 0 0 3px var(--bg)}
.chain-step.done{color:var(--fg-secondary)}
.chain-step.done .chain-dot{background:var(--fg-secondary)}
.chain-step.current{color:var(--accent);font-weight:600}
.chain-step.current .chain-dot{background:var(--accent);box-shadow:0 0 0 3px var(--accent-soft)}
.activity-table{width:100%;margin-top:var(--s4);border-collapse:collapse;font-size:12px}
.activity-table th{padding:0 8px 10px;color:var(--faint);font-size:11px;font-weight:500;text-align:left;border-bottom:1px solid var(--border)}
.activity-table td{padding:10px 8px;border-bottom:1px solid var(--border-soft);color:var(--fg-secondary);white-space:nowrap}
.activity-table th:first-child,.activity-table td:first-child{padding-left:0}
.activity-table th:last-child,.activity-table td:last-child{padding-right:0;text-align:right}
.activity-table .content-cell{color:var(--fg);max-width:180px;overflow:hidden;text-overflow:ellipsis}
.event-device{display:block;color:var(--faint);font-size:11px;margin-top:2px}
.diagnostic-foot{display:flex;align-items:center;justify-content:space-between;gap:var(--s4);margin-top:var(--s4);
  padding-top:var(--s3);border-top:1px solid var(--border-soft);color:var(--faint);font-size:11px}
.diagnostic-foot strong{color:var(--fg-secondary);font-weight:600;font-variant-numeric:tabular-nums}
.device-details{margin-top:var(--s3);color:var(--muted-fg);font-size:11px}
.device-details summary{cursor:pointer;color:var(--fg-secondary);padding:6px 0}
.device-detail{padding:10px 0;border-top:1px solid var(--border-soft);word-break:break-word}
.device-detail strong{color:var(--fg-secondary);font-weight:600}
.side-stack{display:grid;grid-template-rows:auto 1fr;gap:var(--s4)}
.side-stack .card{margin-bottom:0}
.device-hero{display:flex;align-items:center;gap:10px;margin-top:var(--s4);padding-bottom:var(--s4);border-bottom:1px solid var(--border-soft)}
.device-icon{width:36px;height:36px;border-radius:var(--r-md);background:var(--raised);color:var(--fg-secondary);
  display:grid;place-items:center;flex:none;border:1px solid var(--border)}
.device-icon svg.icon{width:18px;height:18px}
.device-name{font-size:13px;font-weight:600;color:var(--fg)}
.device-type{margin-top:3px;color:var(--muted-fg);font-size:11px}
.detail-list{margin:var(--s3) 0 0;padding:0}
.detail-row{display:flex;align-items:center;justify-content:space-between;gap:var(--s4);padding:6px 0;font-size:12px}
.detail-row dt{color:var(--muted-fg)}
.detail-row dd{margin:0;color:var(--fg-secondary);text-align:right;font-variant-numeric:tabular-nums}
.ua-detail{margin-top:10px;color:var(--faint);font-size:11px;line-height:1.5;word-break:break-all}
.legend-card{display:flex;flex-direction:column}
.origin-list{display:grid;gap:var(--s3);margin-top:var(--s4)}
.origin-row{display:grid;grid-template-columns:10px minmax(0,1fr);gap:10px;align-items:start}
.origin-mark{width:7px;height:7px;margin-top:6px;border-radius:50%;background:var(--fg-secondary)}
.origin-mark.hollow{background:transparent;border:1px solid var(--muted-fg)}
.origin-mark.neutral{background:var(--border-strong)}
.origin-name{font-size:12px;color:var(--fg);font-weight:500}
.origin-desc{margin-top:2px;color:var(--muted-fg);font-size:11px}
.legend-note{margin:auto 0 0;padding-top:var(--s4);color:var(--faint);font-size:11px}
.stat-grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:var(--s3)}
.stat{padding:var(--s4) var(--s5);min-height:112px;margin-bottom:0}
.stat-label{color:var(--muted-fg);font-size:12px;font-weight:500}
.stat .n{margin-top:10px;font-size:28px;line-height:1;font-weight:600;font-variant-numeric:tabular-nums;letter-spacing:-.03em;color:var(--fg)}
.stat-meta{margin-top:10px;color:var(--faint);font-size:11px;line-height:1.5;min-height:16px}
.stats-note{grid-column:1/-1;margin:0}

/* ---------- 11. 实时诊断与表格 ---------- */
.live-dev{border:1px solid var(--border);border-radius:var(--r-md);padding:var(--s3);margin:var(--s3) 0;background:var(--subtle)}
.live-rows{margin-top:6px;display:flex;flex-direction:column;gap:4px}
.live-row{display:flex;align-items:center;gap:8px;font-size:12px;flex-wrap:wrap;color:var(--fg-secondary)}
.live-row .muted{font-size:11px}
.live-dev details{margin-top:6px}
.diag{background:var(--subtle);border:1px solid var(--border);border-radius:var(--r-sm);padding:var(--s3);margin:var(--s3) 0;font-size:12px;color:var(--fg-secondary)}
table{width:100%;border-collapse:collapse;font-size:12px}
th,td{text-align:left;padding:10px 8px;border-bottom:1px solid var(--border-soft);vertical-align:middle}
th{color:var(--faint);font-weight:500;font-size:11px;letter-spacing:.02em;background:transparent}
tbody tr{transition:background-color 120ms var(--ease)}
tbody tr:hover{background:var(--subtle)}
tr:last-child td{border-bottom:0}
.meta{color:var(--muted-fg);font-size:11px;word-break:break-all}
.src-detail>summary{cursor:pointer;list-style:none;font-weight:600;outline:none;border-radius:var(--r-xs);color:var(--fg-secondary)}
.src-detail>summary::-webkit-details-marker{display:none}
.src-detail>summary::before{content:"";display:inline-block;width:5px;height:5px;margin-right:8px;
  border-right:1.5px solid var(--muted-fg);border-bottom:1.5px solid var(--muted-fg);transform:rotate(-45deg);
  transition:transform 140ms var(--ease)}
.src-detail[open]>summary::before{transform:rotate(45deg)}
.src-detail>summary:hover{color:var(--accent)}
.src-detail .src-detail-body{margin:8px 0 2px 14px;padding:var(--s3);background:var(--subtle);border:1px solid var(--border);border-radius:var(--r-sm)}
.collapse-bar{display:flex;align-items:center;justify-content:center;gap:6px;cursor:pointer;user-select:none;
  font-size:12px;color:var(--muted-fg);padding:10px 4px 2px;border-top:1px dashed var(--border);margin-top:var(--s3)}
.collapse-bar:hover{color:var(--accent)}
.collapse-bar .chev{width:5px;height:5px;border-right:1.5px solid currentColor;border-bottom:1.5px solid currentColor;
  transform:rotate(45deg);transition:transform 140ms var(--ease)}
.collapse-bar.collapsed .chev{transform:rotate(225deg)}
.longbox{max-height:360px;overflow:auto;border:1px solid var(--border);border-radius:var(--r-md);background:var(--panel)}
.longbox.collapsed{max-height:172px}

/* ---------- 12. 数据页 / 媒体库 / 缓存 ---------- */
.cache-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(190px,1fr));gap:var(--s3);margin:var(--s3) 0}
.cache-item{border:1px solid var(--border);border-radius:var(--r-md);padding:var(--s3);background:var(--subtle)}
.cache-item .cn{font-size:12px;font-weight:600;color:var(--fg)}
.cache-item .cv{font-size:11px;color:var(--muted-fg);margin:4px 0 10px;word-break:break-all}
.lib-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:var(--s3)}
.lib{display:flex;align-items:center;gap:10px;background:var(--subtle);border:1px solid var(--border);
  border-radius:var(--r-md);padding:10px 12px;transition:border-color 140ms var(--ease),background-color 140ms var(--ease)}
.lib .ic{color:var(--muted-fg);display:grid;place-items:center}
.lib .t{font-weight:600;font-size:13px;color:var(--fg)}
.lib .c{font-size:11px;color:var(--muted-fg);font-variant-numeric:tabular-nums}
.lib .pin{display:inline-flex;align-items:center;gap:4px;font-size:11px;color:var(--muted-fg);cursor:pointer;
  white-space:nowrap;padding:2px 7px;border-radius:var(--r-xs);border:1px solid var(--border);background:var(--panel);margin-left:auto}
.lib .pin input{margin:0;accent-color:var(--accent);width:13px;height:13px}
.lib:has(.pin input:checked){border-color:var(--accent-border);background:var(--accent-soft)}
.prio-input{width:72px!important}
.prio-track{height:3px;background:var(--border);border-radius:2px;overflow:hidden;margin-top:4px}
.prio-bar{height:3px;border-radius:2px;background:var(--accent);margin:0}
pre.log{max-height:240px;overflow:auto;background:var(--code-bg);color:var(--code-fg);border-radius:var(--r-sm);
  padding:var(--s3);font-size:11px;line-height:1.6;margin:8px 0 0;white-space:pre-wrap;border:1px solid var(--border)}
#toast{position:fixed;left:50%;bottom:28px;transform:translateX(-50%) translateY(10px);background:var(--primary);color:var(--primary-fg);
  padding:10px 18px;border-radius:var(--r-md);font-size:13px;opacity:0;box-shadow:var(--shadow-lg);
  transition:opacity 180ms var(--ease),transform 180ms var(--ease);pointer-events:none;z-index:1000;max-width:90vw}
#toast.show{opacity:1;transform:translateX(-50%) translateY(0)}
#toast.ok{background:var(--ok);color:#ffffff}
#toast.fail{background:var(--err);color:#ffffff}

/* ---------- 13. 弹窗 ---------- */
.modal-mask{position:fixed;inset:0;background:rgba(9,9,9,.45);display:none;align-items:center;justify-content:center;
  z-index:999;padding:var(--s5);backdrop-filter:blur(2px)}
[data-theme="dark"] .modal-mask{background:rgba(0,0,0,.6)}
.modal-mask.show{display:flex}
.modal{background:var(--panel);border:1px solid var(--border);border-radius:var(--r-xl);width:min(520px,94vw);
  max-height:88vh;overflow:auto;box-shadow:var(--shadow-lg);padding:var(--s5)}
.modal h3{margin:0 0 var(--s4);font-size:14px;font-weight:600;letter-spacing:-.01em;color:var(--fg)}
.modal label.fld{display:block;font-size:12px;color:var(--fg-secondary);font-weight:500;margin:var(--s3) 0 4px}
.modal .modal-foot{display:flex;justify-content:flex-end;gap:var(--s2);margin-top:var(--s5);padding-top:var(--s4);border-top:1px solid var(--border-soft)}

/* ---------- 14. 页面级英雄区（红果页原有独立样式已并入此处） ---------- */
.page-hero{display:flex;align-items:center;gap:12px;padding:0 0 var(--s4)}
.page-hero-mark{width:40px;height:40px;flex:none;border-radius:var(--r-md);display:flex;align-items:center;justify-content:center;
  font-size:16px;font-weight:600;color:var(--fg);background:var(--raised);border:1px solid var(--border)}
.page-hero-txt{min-width:0}
.hero-title{font-size:20px;font-weight:600;letter-spacing:-.02em;display:flex;align-items:center;gap:8px;color:var(--fg);line-height:1.3}
.hero-sub{margin-top:4px;font-size:12px;color:var(--muted-fg);line-height:1.6}

/* ---------- 15. 键值网格 / 字段网格 / 工具条（原 hg-* 语义化） ---------- */
.kv-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:var(--s2)}
.kv-cell{background:var(--subtle);border:1px solid var(--border);border-radius:var(--r-sm);padding:10px 12px;min-width:0}
.kv-k{font-size:11px;color:var(--muted-fg);font-weight:500}
.kv-v{margin-top:4px;font-size:12px;color:var(--fg);word-break:break-all;line-height:1.5}
.card-foot{display:flex;align-items:center;gap:var(--s3);margin-top:var(--s4);padding-top:var(--s3);border-top:1px solid var(--border-soft);flex-wrap:wrap}
.card-foot-note{flex:1;min-width:0;font-size:11px;color:var(--muted-fg);line-height:1.6}
.field-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:var(--s3)}
.chip-row{display:flex;align-items:center;gap:10px;margin-top:var(--s4);flex-wrap:wrap}
.chip-label{font-size:12px;color:var(--muted-fg);flex:none;font-weight:500}
.chip-wrap{display:flex;gap:6px;flex-wrap:wrap}

/* ---------- 16. 移动端导航（默认隐藏） ---------- */
.bottom-nav,.more-menu,.mobile-brand{display:none}

/* ---------- 17. 响应式：平板 ---------- */
@media(max-width:1180px){
  .capability{grid-template-columns:1fr;gap:var(--s4)}
  .capability-list{grid-template-columns:repeat(2,minmax(0,1fr))}
  .overview-grid{grid-template-columns:1fr}
  .side-stack{grid-template-columns:1fr 1fr;grid-template-rows:auto}
  .stat-grid{grid-template-columns:repeat(2,minmax(0,1fr))}
}
@media(max-width:1024px){
  :root{--sidebar-w:228px}
  .content{padding:var(--s6) var(--s5) var(--s8)}
  .topbar{padding:0 var(--s5)}
}
@media(max-width:900px){
  .capability-item span{white-space:normal}
  .card-head{display:block}
  .card-actions{margin-top:var(--s2);flex-wrap:wrap}
  .icon-action{white-space:nowrap}
}
/* ---------- 18. 响应式：手机（底部五入口 + 更多面板） ---------- */
@media(max-width:760px){
  .layout{display:block;min-height:100dvh}
  .sidebar{display:none}
  .main{width:100%;min-height:100dvh}
  .topbar{height:52px;padding:0 var(--s4);gap:var(--s2)}
  .breadcrumb{display:none}
  .mobile-brand{display:flex}
  .local-label{display:none}
  .content{max-width:100%;padding:var(--s5) var(--s4) calc(84px + env(safe-area-inset-bottom,0px))}
  h2.page-title{font-size:21px}
  .page-head{flex-direction:column;gap:var(--s2);margin-bottom:var(--s4)}
  .page-meta{display:none}
  .page-desc{margin-bottom:var(--s4)}
  .card{padding:var(--s4);margin-bottom:var(--s3);border-radius:var(--r-lg)}
  .card-title{font-size:14px}
  .now-playing{padding:var(--s3)}
  .now-title{font-size:16px}
  .chain-step{font-size:11px}
  .live-label{display:flex;margin:4px 0 0}
  .activity-table th:nth-child(2),.activity-table td:nth-child(2){display:none}
  .activity-table .content-cell{max-width:128px}
  .diagnostic-foot{display:block}
  .diagnostic-foot span{display:block;margin-top:3px}
  .stat-grid{grid-template-columns:repeat(2,minmax(0,1fr));gap:var(--s2)}
  .stat{padding:var(--s3);min-height:104px}
  .stat .n{font-size:24px}
  .stat-meta{font-size:11px}
  .lib-grid,.cache-grid{grid-template-columns:1fr}
  .capability-list{grid-template-columns:repeat(2,minmax(0,1fr))}
  .capability-item{padding:8px 10px}
  input[type=text],input[type=number],input[type=password],textarea,select{font-size:16px}
  input[type=text],input[type=password],textarea,select{min-height:42px}
  input[type=number]{min-height:38px}
  main button:not(.small){min-height:38px}
  main button.small{min-height:32px}
  .btn-row{gap:var(--s2)}
  .row>input[type=text],.row>input[type=password]{flex:1 1 100%!important;max-width:none!important;min-width:0!important}
  #addGrid{grid-template-columns:1fr!important;gap:var(--s3)!important}
  #srcFilter{margin-left:0!important;max-width:100%!important;width:100%!important;order:10;font-size:16px!important}
  #tmdbKey{min-width:0!important;flex:1 1 100%!important}
  #libManage{max-height:420px!important}
  #libManage>div{flex-wrap:wrap}
  .card>table,.card>.stack table{display:block;overflow-x:auto;max-width:100%;white-space:nowrap}
  .activity-table{display:table!important;white-space:nowrap}
  .activity-table th,.activity-table td{white-space:nowrap}
  .source-list-card table thead{display:none}
  .source-list-card table tbody{display:grid;gap:var(--s3)}
  .source-list-card table tbody tr[data-id]{display:grid;grid-template-columns:24px minmax(0,1fr) auto auto;gap:8px;
    padding:var(--s3);border:1px solid var(--border);border-radius:var(--r-md);background:var(--panel)}
  .source-list-card table tbody tr[data-id] td{display:block;padding:0;border:0;white-space:normal!important}
  .source-list-card table tbody tr[data-id] td:nth-child(1){grid-column:1;grid-row:1;padding-top:2px}
  .source-list-card table tbody tr[data-id] td:nth-child(2){grid-column:1/5;grid-row:2;display:flex;flex-wrap:wrap;gap:8px}
  .source-list-card table tbody tr[data-id] td:nth-child(3){grid-column:2;grid-row:1;min-width:0}
  .source-list-card table tbody tr[data-id] td:nth-child(4){grid-column:1/3;grid-row:3;align-self:center}
  .source-list-card table tbody tr[data-id] td:nth-child(5){grid-column:3/5;grid-row:1;justify-self:end}
  .source-list-card table tbody tr[data-id] td:nth-child(6){grid-column:3;grid-row:3;justify-self:end}
  .source-list-card table tbody tr[data-id] td:nth-child(7){grid-column:4;grid-row:3;justify-self:end}
  .source-list-card table tbody tr:not([data-id]){display:block;text-align:center;padding:var(--s3)}
  .source-list-card table tbody tr:not([data-id]) td{display:block;border:0}
  .source-list-card td:nth-child(2) label{margin-left:0!important;font-size:12px!important}
  .source-list-card td[data-st]::before{content:"状态：";color:var(--faint);margin-right:4px}
  .source-list-card .src-detail>summary{overflow-wrap:anywhere}
  .source-list-card .src-detail .src-detail-body{min-width:0;margin-left:0}
  .longbox{max-height:56vh}
  .longbox.collapsed{max-height:240px}
  .modal{padding:var(--s4);max-height:86dvh}
  #panFrame{height:70dvh!important}
  .seg{display:flex}
  .seg button{flex:1;padding:0 10px}
  .kv-grid{grid-template-columns:1fr}
  .card-foot{flex-wrap:wrap}
  #toast{bottom:calc(84px + env(safe-area-inset-bottom,0px));font-size:12px}
  .bottom-nav{display:flex;position:fixed;left:0;right:0;bottom:0;z-index:45;height:calc(60px + env(safe-area-inset-bottom,0px));
    box-sizing:border-box;align-items:stretch;background:color-mix(in srgb,var(--bg) 92%,transparent);
    backdrop-filter:saturate(180%) blur(10px);border-top:1px solid var(--border);padding:0 4px env(safe-area-inset-bottom,0px)}
  .bottom-nav .nav-item{flex:1;min-width:0;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:3px;
    height:60px;text-align:center;padding:6px 2px;font-size:11px;font-weight:500;border:0;border-radius:0;background:transparent;
    color:var(--muted-fg);white-space:nowrap}
  .bottom-nav .nav-item svg.icon{width:18px;height:18px}
  .bottom-nav .nav-item:hover{background:transparent}
  .bottom-nav .nav-item.active{background:transparent;color:var(--accent)}
  .bottom-nav .nav-item.active svg.icon{color:var(--accent)}
  .bottom-nav .nav-item.active::before{content:"";position:absolute;top:0;left:50%;transform:translateX(-50%);
    width:24px;height:2px;border-radius:0 0 2px 2px;background:var(--accent)}
  .more-menu{position:fixed;left:10px;right:10px;bottom:calc(70px + env(safe-area-inset-bottom,0px));z-index:46;
    grid-template-columns:repeat(2,minmax(0,1fr));gap:6px;padding:var(--s3);background:var(--panel);
    border:1px solid var(--border);border-radius:var(--r-lg);box-shadow:var(--shadow-lg);max-height:64dvh;overflow-y:auto}
  .more-menu.show{display:grid}
  .more-menu .nav-item{min-height:44px;font-size:13px;border:1px solid var(--border);background:var(--subtle);padding:10px}
  .more-menu .nav-item.active{background:var(--accent-soft);border-color:var(--accent-border);color:var(--accent)}
}
@media(max-width:380px){
  .content{padding-left:10px;padding-right:10px}
  .card{padding:var(--s3)}
  .stat-grid{grid-template-columns:1fr}
  .capability-list{grid-template-columns:1fr}
  .activity-table th:nth-child(5),.activity-table td:nth-child(5){display:none}
}
/* ---------- 19. 兼容与补齐 ---------- */
.page>h2.page-title{margin:0 0 var(--s5)}
.page-head h2.page-title{margin-bottom:0}
.input{background:var(--panel);border:1px solid var(--border-strong);border-radius:var(--r-sm);color:var(--fg);
  padding:8px 11px;min-height:36px;font-size:13px;min-width:0}
.input:focus{outline:none;border-color:var(--accent);box-shadow:0 0 0 3px var(--ring)}
.sub{font-size:12px;color:var(--muted-fg)}
.en,.lf,.sa{display:inline-flex;align-items:center;gap:5px;font-size:12px;color:var(--muted-fg);cursor:pointer;line-height:1.5}
[data-theme="dark"] [style*="color:#666666"]{color:var(--muted-fg)!important}
[data-theme="dark"] [style*="color:#727272"]{color:var(--muted-fg)!important}
[data-theme="dark"] [style*="color:#9f9f9f"],[data-theme="dark"] [style*="color:#626262"]{color:var(--warn)!important}
[data-theme="dark"] [style*="color:#8f8f8f"],[data-theme="dark"] [style*="color:#7f7f7f"]{color:var(--ok)!important}
@media(prefers-reduced-motion:reduce){
  *,*::before,*::after{animation:none!important;transition:none!important;scroll-behavior:auto!important}
}
/* ============================================================
   20. 视觉美化层 v1 —— 对齐 preview-1 概览稿 / preview-3 组件稿
   基调：石墨深底 + 酒红/青绿双强调 + 8~10px 圆角 + 1px 细描边
   说明：仅覆盖令牌与质感，不改动任何结构与交互逻辑
   ============================================================ */

/* --- 20.1 深色主题令牌重定义（设计稿色板） --- */
[data-theme="dark"]{
  --bg:#0d0d0d;
  --panel:#1a1a1a;
  --sidebar:#121212;
  --raised:#222222;
  --subtle:#171717;
  --hover:#242424;
  --fg:#f5f5f5;
  --fg-secondary:#c8c8c8;
  --muted-fg:#999999;
  --faint:#767676;
  --border:#333333;
  --border-strong:#454545;
  --border-soft:#262626;
  --primary:#7e7e7e;
  --primary-fg:#111111;
  --primary-hover:#919191;
  --accent:#7e7e7e;
  --accent-soft:rgba(126,126,126,.14);
  --accent-border:rgba(126,126,126,.34);
  --ring:rgba(126,126,126,.22);
  --focus:rgba(177,177,177,.45);
  --ok:#b1b1b1;
  --ok-soft:rgba(177,177,177,.12);
  --ok-border:rgba(177,177,177,.30);
  --warn:#b6b6b6;
  --warn-soft:rgba(182,182,182,.12);
  --warn-border:rgba(182,182,182,.30);
  --err:#8a8a8a;
  --err-soft:rgba(138,138,138,.12);
  --err-border:rgba(138,138,138,.30);
  --code-bg:#0b0b0b;
  --code-fg:#d6d6d6;
  --shadow-xs:0 1px 2px rgba(0,0,0,.5);
  --shadow-sm:0 1px 3px rgba(0,0,0,.55),0 1px 2px rgba(0,0,0,.45);
  --shadow-md:0 6px 18px rgba(0,0,0,.55);
  --shadow-lg:0 20px 48px rgba(0,0,0,.65);
}

/* --- 20.2 浅色主题同色系映射（降饱和保证对比度） --- */
:root:not([data-theme="dark"]){
  --accent:#616161;
  --accent-soft:rgba(97,97,97,.08);
  --accent-border:rgba(97,97,97,.24);
  --ring:rgba(97,97,97,.16);
  --focus:rgba(122,122,122,.35);
  --ok:#707070;
  --ok-soft:rgba(112,112,112,.10);
  --ok-border:rgba(112,112,112,.24);
}

/* --- 20.3 全局质感：选区 / 滚动条 --- */
::selection{background:var(--accent-soft);color:var(--fg)}
*::-webkit-scrollbar{width:10px;height:10px}
*::-webkit-scrollbar-track{background:transparent}
*::-webkit-scrollbar-thumb{background:var(--border);border-radius:99px;border:2px solid transparent;background-clip:content-box}
*::-webkit-scrollbar-thumb:hover{background:var(--border-strong);background-clip:content-box}

/* --- 20.4 侧栏 / 顶栏 --- */
[data-theme="dark"] .sidebar{background:#141414;border-right:1px solid var(--border-soft)}
.brand-mark{background:#141414;border-color:var(--accent-border)}
.nav-item{margin-bottom:2px;font-weight:500}
.nav-item:not(.active):hover{background:var(--hover);color:var(--fg)}
.nav-item.active{background:#141414;color:var(--accent);font-weight:600}
.nav-item.active svg.icon{color:var(--accent)}
.nav-item.active::before{width:3px;height:18px;background:var(--accent);box-shadow:0 0 10px rgba(126,126,126,.5)}
.nav-group-label{letter-spacing:.1em;padding-top:var(--s5)}
.topbar{border-bottom:1px solid var(--border-soft);background:color-mix(in srgb,var(--bg) 80%,transparent);backdrop-filter:blur(12px) saturate(160%)}
.local-label,.theme-toggle{background:var(--raised)}
.theme-toggle:hover{border-color:var(--accent-border);color:var(--accent)}

/* --- 20.5 卡片：圆角 / 描边 / 悬停 --- */
.card{border-radius:var(--r-md);border:1px solid var(--border);box-shadow:var(--shadow-xs);
  transition:border-color 200ms var(--ease),box-shadow 200ms var(--ease),transform 200ms var(--ease)}
[data-theme="dark"] .card{background:#141414}
.card:hover{border-color:var(--border-strong)}
.stat,.lib,.cache-item,.capability-item{transition:border-color 200ms var(--ease),box-shadow 200ms var(--ease),transform 200ms var(--ease)}
.stat:hover,.lib:hover,.cache-item:hover{transform:translateY(-1px);box-shadow:var(--shadow-md);border-color:var(--accent-border)}
.card.capability{position:relative;overflow:hidden}
.card.capability::after{content:"";position:absolute;left:0;top:0;bottom:0;width:3px;
  background:#141414}
.stat{border-radius:var(--r-md)}

/* --- 20.6 排版刻度 --- */
h2.page-title{font-size:20px;letter-spacing:-.015em}
.page-desc{font-size:13px;line-height:1.7;max-width:78ch}
.card-title{font-size:14px;letter-spacing:0}
.card-sub{font-size:12px;line-height:1.7}
.eyebrow{color:var(--accent);letter-spacing:.1em}

/* --- 20.7 按钮与控件 --- */
.btn.primary,button.primary{background:#141414;
  border-color:var(--primary);color:var(--primary-fg);box-shadow:0 1px 2px rgba(0,0,0,.28)}
.btn.primary:hover,button.primary:hover{background:#141414;
  border-color:var(--primary-hover);color:var(--primary-fg)}
.btn,.main button{border-radius:var(--r-sm)}
.input:focus,input:focus,textarea:focus,select:focus{outline:none;border-color:rgba(177,177,177,.75);
  box-shadow:0 0 0 3px rgba(177,177,177,.16)}
:root:not([data-theme="dark"]) .input:focus,:root:not([data-theme="dark"]) input:focus,
:root:not([data-theme="dark"]) textarea:focus,:root:not([data-theme="dark"]) select:focus{
  border-color:rgba(112,112,112,.65);box-shadow:0 0 0 3px rgba(112,112,112,.14)}

/* --- 20.8 表格 --- */
thead th{font-size:12px;font-weight:600;color:var(--muted-fg);letter-spacing:.02em;
  border-bottom:1px solid var(--border)}
tbody tr:hover{background:var(--hover)}
.source-list-card table tbody tr[data-id]:hover{border-color:var(--accent-border)}
.table-source tbody tr[data-id]:hover,.source-list-card table tbody tr[data-id]:hover{background:var(--panel)}

/* --- 20.9 状态语义 --- */
.dot.ok::before{box-shadow:0 0 0 3px var(--ok-soft)}
.dot.bad::before{box-shadow:0 0 0 3px var(--err-soft)}
.tag.on,.hg-tag.on,.pill.on,.hg-pill.on{color:var(--ok);background:var(--ok-soft);border-color:var(--ok-border)}
.badge{border-radius:var(--r-sm)}

/* --- 20.10 统计卡 --- */
.stat-label{letter-spacing:.02em}
.stat .n{font-size:30px;letter-spacing:-.035em}
.stat-meta{font-size:11px}

/* --- 20.11 细节：链式步骤 / 图例点 --- */
.chain-step.current .chain-dot{box-shadow:0 0 0 3px var(--accent-soft)}
.origin-mark{box-shadow:0 0 0 1px var(--border)}

/* --- 20.12 对比度与呼吸感微调 v1.1 --- */
[data-theme="dark"]{--faint:#8a8a8a;--muted-fg:#a2a2a2;--fg-secondary:#d2d2d2}
.device-type,.origin-desc,.stat-meta,.legend-note{color:var(--muted-fg)}
.stat-label{color:var(--fg-secondary)}
.detail-row dt{color:var(--muted-fg)}
.detail-row dd{color:var(--fg)}
.stat-grid{gap:var(--s4)}
.stat{padding:var(--s5)}
@media (max-width:1080px){
  .stat .n{font-size:26px}
  .stat-grid{gap:var(--s3)}
}
@media (max-width:720px){
  h2.page-title{font-size:20px}
  .card{border-radius:var(--r-md)}
  .stat .n{font-size:24px}
}

/* --- 20.13 页头 / 键值栅格 / 开关 / 频道胶囊 质感 v1.2 --- */
[data-theme="dark"]{--hg:#757575;--hg-soft:rgba(117,117,117,.14);--hg-border:rgba(117,117,117,.34)}
:root:not([data-theme="dark"]){--hg:#575757;--hg-soft:rgba(87,87,87,.08);--hg-border:rgba(87,87,87,.24)}

.page-hero{display:flex;align-items:center;gap:14px;padding:14px 16px 14px 18px;margin-bottom:var(--s4);
  border:1px solid var(--border);border-radius:var(--r-md);background:var(--panel);
  position:relative;overflow:hidden;box-shadow:var(--shadow-xs)}
[data-theme="dark"] .page-hero{background:#141414}
.page-hero::after{content:"";position:absolute;left:0;top:0;bottom:0;width:3px;
  background:#141414}
.page-hero-mark{width:42px;height:42px;flex:none;border-radius:11px;display:flex;align-items:center;
  justify-content:center;font-size:16px;font-weight:700;letter-spacing:0;
  color:var(--hg);background:var(--hg-soft);border:1px solid var(--hg-border)}
.hero-title{display:flex;align-items:center;gap:9px;font-size:18px;font-weight:600;letter-spacing:-.012em;color:var(--fg)}
.hero-sub{font-size:12px;color:var(--muted-fg);line-height:1.72;margin-top:4px;max-width:82ch}

.kv-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:1px;
  background:var(--border-soft);border:1px solid var(--border-soft);border-radius:var(--r-md);
  overflow:hidden;margin-top:12px}
.kv-cell{background:var(--panel);padding:12px 14px}
[data-theme="dark"] .kv-cell{background:#181818}
.kv-k{font-size:11px;color:var(--muted-fg);letter-spacing:.02em;margin-bottom:7px}
.kv-v{font-size:13px;color:var(--fg);line-height:1.5;word-break:break-all}
.kv-v.mono{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:12px;letter-spacing:0}

.pill{display:inline-flex;align-items:center;gap:5px;height:22px;padding:0 9px;border-radius:99px;
  font-size:11px;font-weight:600;border:1px solid var(--border);background:var(--raised);color:var(--muted-fg);
  vertical-align:middle}
.pill::before{content:"";width:6px;height:6px;border-radius:50%;background:currentColor;opacity:.85;flex:none}
.pill.on{color:var(--ok);background:var(--ok-soft);border-color:var(--ok-border)}
.pill.off{color:var(--muted-fg);background:var(--subtle);border-color:var(--border)}
.pill.bad{color:var(--err);background:var(--err-soft);border-color:var(--err-border)}

.switch-row{display:flex;gap:12px;align-items:flex-start;padding:13px 0;cursor:pointer;
  border-bottom:1px dashed var(--border-soft)}
.switch-row:last-of-type{border-bottom:0;padding-bottom:2px}
.switch-row>span{font-size:13px;color:var(--fg);line-height:1.5;flex:1}
.switch-row .sub{display:block;font-size:12px;color:var(--muted-fg);line-height:1.68;margin-top:5px}
.switch-row input[type=checkbox]{-webkit-appearance:none;appearance:none;flex:none;width:36px;height:20px;
  border-radius:99px;background:var(--border);border:1px solid var(--border);position:relative;
  margin:2px 0 0;cursor:pointer;transition:background 180ms var(--ease),border-color 180ms var(--ease)}
.switch-row input[type=checkbox]::after{content:"";position:absolute;top:2px;left:2px;width:14px;height:14px;
  border-radius:50%;background:#ffffff;transition:transform 180ms var(--ease);box-shadow:0 1px 2px rgba(0,0,0,.35)}
.switch-row input[type=checkbox]:checked{background:var(--accent);border-color:var(--accent)}
.switch-row input[type=checkbox]:checked::after{transform:translateX(16px)}
.switch-row input[type=checkbox]:focus-visible{outline:none;box-shadow:0 0 0 3px var(--ring)}
.switch-row:hover>span{color:var(--fg)}

.field-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:var(--s4)}
.field>span{display:block;font-size:12px;font-weight:500;color:var(--muted-fg);margin-bottom:6px;letter-spacing:.01em}

.chip-row{display:flex;align-items:flex-start;gap:12px;flex-wrap:wrap;margin-top:14px;padding-top:14px;
  border-top:1px dashed var(--border-soft)}
.chip-label{font-size:12px;font-weight:500;color:var(--muted-fg);flex:none;padding-top:6px}
.chip-wrap{display:flex;flex-wrap:wrap;gap:8px;flex:1;min-width:0}
.chip{display:inline-flex;align-items:center;gap:6px;height:26px;padding:0 11px;border-radius:99px;
  font-size:12px;line-height:1;border:1px solid var(--border);background:var(--subtle);
  color:var(--fg-secondary);cursor:pointer;
  transition:color 160ms var(--ease),border-color 160ms var(--ease),background 160ms var(--ease)}
.chip:hover{border-color:var(--hg-border);color:var(--fg)}
.chip.on{color:var(--hg);background:var(--hg-soft);border-color:var(--hg-border);font-weight:600}

.card-foot-note{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;
  margin-top:14px;padding-top:12px;border-top:1px solid var(--border-soft)}
.card-foot-note .hint{font-size:12px;color:var(--muted-fg);line-height:1.62}

button.small,.btn.small{padding:6px 14px;font-size:12px;height:auto;min-height:30px}
button.ghost,.btn.ghost{background:transparent;border:1px solid var(--border);color:var(--fg-secondary)}
button.ghost:hover,.btn.ghost:hover{border-color:var(--accent-border);color:var(--accent);background:var(--hover)}
select{background:var(--raised);border:1px solid var(--border);border-radius:var(--r-sm);color:var(--fg);
  padding:8px 10px;font-size:13px}
select:hover{border-color:var(--border-strong)}

/* --- 20.14 深色可读性与开关语义微调 v1.3 --- */
[data-theme="dark"]{--faint:#909090;--muted-fg:#adadad}
[data-theme="dark"] .hero-sub,[data-theme="dark"] .switch-row .sub,
[data-theme="dark"] .card-foot-note .hint,[data-theme="dark"] .kv-k,
[data-theme="dark"] .chip-label,[data-theme="dark"] .field>span{color:#b4b4b4}
[data-theme="dark"] .kv-v{color:#f0f0f0}
.switch-row input[type=checkbox]:checked{background:var(--ok);border-color:var(--ok)}
.switch-row input[type=checkbox]:checked:hover{background:color-mix(in srgb,var(--ok) 88%,#000000)}
:root:not([data-theme="dark"]) input:not([type=checkbox]):not([type=radio]),
:root:not([data-theme="dark"]) textarea,:root:not([data-theme="dark"]) select{
  background:#ffffff;border:1px solid #d8d8d8;color:#1a1a1a}
:root:not([data-theme="dark"]) input::placeholder,:root:not([data-theme="dark"]) textarea::placeholder{color:#9a9a9a}
:root:not([data-theme="dark"]) .kv-cell{background:#fafafa}
:root:not([data-theme="dark"]) .chip{background:#f4f4f4;border-color:#dcdcdc}
:root:not([data-theme="dark"]) .chip.on{background:var(--hg-soft);border-color:var(--hg-border);color:var(--hg)}

@media (max-width:720px){
  .page-hero{padding:12px 14px}
  .page-hero-mark{width:36px;height:36px;font-size:14px;border-radius:9px}
  .hero-title{font-size:16.5px}
  .kv-grid{grid-template-columns:1fr}
  .field-grid{grid-template-columns:1fr}
}

/* ---------- 21. 运行概览复刻层 v2（设计稿 1:1） ---------- */
/* 概览页按设计稿 1708px 内容宽 1:1 铺开（不支持 :has 的浏览器自动回退原 1320 宽） */
body:has(.page.active#page-overview) .content{max-width:1390px;padding-left:0;padding-right:0}
#page-overview{
  --ov-bg:#090909; --ov-card:#171717; --ov-card-hi:#101010; --ov-line:#1f1f1f; --ov-sep:#202020;
  --ov-fg:#f1f1f1; --ov-fg2:#868686; --ov-fg3:#676767; --ov-accent:#787878; --ov-ok:#8b8b8b;
  --ov-ico:#292929; --ov-ico-fg:#f1f1f1; --ov-eyebrow:#8a8a8a;
  --ov-ghost-bg:#171717; --ov-ghost-bd:#2b2b2b; --ov-ghost-fg:#bababa;
  --ov-badge-fg:#afafaf; --ov-badge-bg:rgba(139,139,139,.16); --ov-badge-bd:rgba(139,139,139,.28);
  --ov-shadow:0 1px 2px rgba(0,0,0,.30);
  padding:11px 12px 28px; background:var(--ov-bg); color:var(--ov-fg);
}
html:not([data-theme="dark"]) #page-overview{
  --ov-bg:#f4f4f4; --ov-card:#ffffff; --ov-card-hi:#fafafa; --ov-line:#e2e2e2; --ov-sep:#e6e6e6;
  --ov-fg:#191919; --ov-fg2:#6a6a6a; --ov-fg3:#868686; --ov-accent:#696969; --ov-ok:#7b7b7b;
  --ov-ico:#ededed; --ov-ico-fg:#555555; --ov-eyebrow:#828282;
  --ov-ghost-bg:#ffffff; --ov-ghost-bd:#dddddd; --ov-ghost-fg:#464646;
  --ov-badge-fg:#606060; --ov-badge-bg:rgba(123,123,123,.10); --ov-badge-bd:rgba(123,123,123,.22);
  --ov-shadow:0 1px 2px rgba(23,23,23,.05);
}
#page-overview .ov-head{display:flex;align-items:flex-start;justify-content:space-between;gap:24px;
  padding:11px 0 12px;border-bottom:1px solid var(--ov-sep);margin-bottom:18px}
#page-overview .ov-head-l{min-width:0}
#page-overview .ov-title{margin:6px 0 0;font-size:28px;line-height:1.2;font-weight:600;letter-spacing:-.02em;color:var(--ov-fg)}
#page-overview .ov-desc{margin:9px 0 0;font-size:16px;line-height:1.5;color:var(--ov-fg2);max-width:72ch}
#page-overview .ov-head-r{display:flex;align-items:center;gap:12px;padding-top:8px;flex:0 0 auto}
#page-overview .ov-updated{font-size:13px;color:var(--ov-fg3);white-space:nowrap;margin-right:4px}
#page-overview .ov-btn{display:inline-flex;align-items:center;justify-content:center;gap:7px;height:37px;padding:0 15px;
  border-radius:8px;font-size:14px;font-weight:500;font-family:inherit;cursor:pointer;white-space:nowrap;
  border:1px solid transparent;transition:color .15s,border-color .15s,filter .15s}
#page-overview .ov-btn svg{width:15px;height:15px;fill:none;stroke:currentColor;stroke-width:1.8;stroke-linecap:round;stroke-linejoin:round}
#page-overview .ov-btn.ghost{background:var(--ov-ghost-bg);color:var(--ov-ghost-fg);border-color:var(--ov-ghost-bd)}
#page-overview .ov-btn.ghost:hover{color:var(--ov-fg);border-color:var(--ov-fg3)}
#page-overview .ov-btn.primary{background:var(--ov-accent);color:#ffffff;border-color:var(--ov-accent)}
#page-overview .ov-btn.primary:hover{filter:brightness(1.07)}

#page-overview .ov-grid{display:grid;grid-template-columns:minmax(0,1fr);gap:19px;align-items:start}
#page-overview .ov-col{display:flex;flex-direction:column;gap:17px;min-width:0;justify-content:flex-start}
#page-overview .ov-col + .ov-col{gap:17px}

#page-overview .ov-card{background:var(--ov-card);border:1px solid var(--ov-line);border-radius:8px;
  padding:15px 24px 34px;box-shadow:var(--ov-shadow);min-width:0}
#page-overview .ov-card.raised{background:var(--ov-card-hi)}
#page-overview .ov-eyebrow{font-size:11px;font-weight:600;letter-spacing:.16em;text-transform:uppercase;
  color:var(--ov-eyebrow);margin-bottom:15px}
#page-overview .ov-card-title{margin:0;font-size:20px;line-height:1.25;font-weight:600;letter-spacing:-.01em;color:var(--ov-fg)}
#page-overview .ov-card-sub{margin:4px 0 0;font-size:14px;line-height:1.55;color:var(--ov-fg2)}
#page-overview .ov-card-head{display:flex;align-items:center;justify-content:space-between;gap:14px;margin-top:0}
#page-overview .ov-card-head.inline{justify-content:flex-start}
#page-overview .ov-card-head.inline .ov-card-title{flex:0 0 373px;min-width:0}
#page-overview .ov-badge{display:inline-flex;align-items:center;height:22px;padding:0 9px;border-radius:11px;
  font-size:13px;font-weight:500;line-height:1;color:var(--ov-badge-fg);
  background:var(--ov-badge-bg);border:1px solid var(--ov-badge-bd);white-space:nowrap}
#page-overview .ov-badge.off{color:var(--ov-fg2);background:transparent;border-color:var(--ov-line)}

#page-overview .ov-caps{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:21px;margin-top:24px}
#page-overview .ov-cap{display:flex;align-items:center;gap:14px;padding:9px 14px;min-height:56px;box-sizing:border-box;
  border:1px solid var(--ov-line);border-radius:8px;background:var(--ov-card-hi)}
#page-overview .ov-cap-ico{flex:0 0 30px;width:30px;height:30px;border-radius:50%;background:var(--ov-ico);
  display:flex;align-items:center;justify-content:center}
#page-overview .ov-cap-ico svg{width:16px;height:16px;fill:none;stroke:var(--ov-ico-fg);stroke-width:1.9;stroke-linecap:round;stroke-linejoin:round}
#page-overview .ov-cap-body{min-width:0}
#page-overview .ov-cap-t{font-size:16px;font-weight:500;line-height:1.35;color:var(--ov-fg)}
#page-overview .ov-cap-s{font-size:13px;line-height:1.4;color:var(--ov-fg2);margin-top:6px}

#page-overview .ov-switch-row{display:flex;align-items:center;gap:16px;margin-top:12px;cursor:pointer;user-select:none}
#page-overview .ov-switch-row input{position:absolute;opacity:0;width:0;height:0}
#page-overview .ov-switch{flex:0 0 52px;width:52px;height:28px;border-radius:14px;position:relative;
  background:rgba(120,120,120,.22);border:1px solid rgba(120,120,120,.45);transition:background .18s,border-color .18s}
#page-overview .ov-switch::after{content:"";position:absolute;top:3px;left:3px;width:20px;height:20px;border-radius:50%;
  background:var(--ov-accent);transition:transform .18s,background .18s}
#page-overview .ov-switch-row input:checked + .ov-switch{background:var(--ov-accent);border-color:var(--ov-accent)}
#page-overview .ov-switch-row input:checked + .ov-switch::after{transform:translateX(24px);background:#ffffff}
#page-overview .ov-switch-row input:focus-visible + .ov-switch{outline:2px solid var(--ov-fg3);outline-offset:2px}
#page-overview .ov-switch-label{font-size:16px;color:var(--ov-fg);font-weight:400}
#page-overview .ov-sep{height:1px;background:var(--ov-sep);margin:30px 0 0}
#page-overview .ov-card-foot{display:flex;align-items:center;justify-content:space-between;gap:16px;margin-top:22px;
  font-size:14px;color:var(--ov-fg2)}
#page-overview .ov-link{color:var(--ov-fg2);text-decoration:none;border-bottom:1px solid transparent;cursor:pointer}
#page-overview .ov-link:hover{color:var(--ov-fg);border-bottom-color:var(--ov-fg3)}
#page-overview .ov-hint{margin-top:12px;font-size:13px;line-height:1.5;color:var(--ov-fg3)}
#page-overview .ov-hint:empty{display:none}
#page-overview .ov-hint ul{margin:6px 0 0;padding-left:18px}
#page-overview .ov-hint li{margin:2px 0}

#page-overview .ov-live{display:inline-flex;align-items:center;font-size:14px;color:var(--ov-fg2);cursor:pointer}
#page-overview .ov-live{
  display:inline-flex;align-items:center;height:26px;padding:0 10px;border-radius:999px;
  background:rgba(189,189,189,.08);border:1px solid rgba(189,189,189,.22);cursor:pointer}
#page-overview .ov-live .dot{
  width:auto !important;height:auto !important;margin-right:0 !important;background:transparent !important;
  box-shadow:none !important;display:inline-flex;align-items:center;gap:6px;
  font-size:11px;color:#898989;letter-spacing:.04em}
#page-overview .ov-live .dot::before{
  content:"";width:6px;height:6px;border-radius:50%;flex:none;
  background:#bdbdbd;box-shadow:0 0 0 3px rgba(189,189,189,.15),0 0 10px rgba(189,189,189,.85)}
#page-overview .ov-live .dot.bad::before{background:#989898;box-shadow:0 0 0 3px rgba(152,152,152,.16)}
#page-overview .ov-live .dot.ok{background:var(--ov-ok);box-shadow:0 0 0 3px rgba(139,139,139,.17)}
#page-overview .ov-live .dot.bad{background:var(--ov-accent);box-shadow:0 0 0 3px rgba(120,120,120,.17)}
#page-overview .ov-diag-actions{display:flex;align-items:center;gap:14px;flex:0 0 auto}
#page-overview .ov-icon{display:inline-flex;align-items:center;justify-content:center;width:22px;height:22px;color:var(--ov-fg2)}
#page-overview .ov-icon svg{width:18px;height:18px;fill:none;stroke:currentColor;stroke-width:1.7;stroke-linecap:round;stroke-linejoin:round}
#page-overview .ov-icon:hover{color:var(--ov-fg)}

#page-overview .ov-kv{margin-top:13px}
#page-overview .ov-row{display:flex;align-items:center;justify-content:space-between;gap:18px;
  font-size:14px;line-height:1.5;padding:6px 0}
#page-overview .ov-row > span{color:var(--ov-fg3);flex:0 0 auto}
#page-overview .ov-row > strong{color:var(--ov-fg);font-weight:400;text-align:right;min-width:0;
  overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
#page-overview .ov-kv.tight{margin-top:14px}
#page-overview .ov-kv.tight .ov-row{padding:6px 0}
#page-overview .ov-concl{position:relative;margin-top:36px;padding-left:20px;font-size:14px;line-height:1.7;color:var(--ov-fg2)}
#page-overview .ov-concl::before{content:"";position:absolute;left:0;top:3px;bottom:3px;width:6px;border-radius:2px;background:var(--ov-line)}
#page-overview .ov-concl b{color:var(--ov-fg);font-weight:500}
#page-overview .ov-ua{margin-top:26px;padding-left:22px;font-size:13px;line-height:1.7;color:var(--ov-fg3);
  word-break:break-all;font-family:ui-monospace,Menlo,Consolas,monospace}
#page-overview .ov-skel{margin-top:36px;display:flex;flex-direction:column;gap:17px}
#page-overview .ov-skel span{display:block;height:16px;border-radius:4px;background:var(--ov-card-hi)}
#page-overview .ov-detail{margin-top:22px}
#page-overview .ov-details summary{cursor:pointer;font-size:13px;color:var(--ov-fg3);margin-bottom:12px}
#page-overview #liveDiagnosis{display:none}
#page-overview .ov-hide{display:none}
#page-overview .stat-grid{margin-top:46px}
#page-overview .ov-btn:focus-visible,#page-overview .ov-icon:focus-visible{outline:2px solid var(--ov-fg3);outline-offset:2px}
@media (max-width:1180px){
  #page-overview .ov-grid{grid-template-columns:minmax(0,1fr)}
  #page-overview .ov-col{gap:22px}
  #page-overview .ov-card-head.inline .ov-card-title{flex:0 0 auto}
  #page-overview .ov-head{flex-direction:column;gap:12px}
  #page-overview .ov-head-r{padding-top:0;flex-wrap:wrap}
}


/* ===== 42. 红果短剧页（已令牌化：背景/文本/描边/主色全部引用全局设计令牌，随主题切换） ===== */

#page-hongguo{
  --hgx-bg:transparent; --hgx-card:var(--panel); --hgx-cell:var(--subtle);
  --hgx-line:var(--border); --hgx-line2:var(--border-strong);
  --hgx-fg:var(--fg); --hgx-fg2:var(--fg-secondary); --hgx-fg3:var(--muted-fg); --hgx-fg4:var(--muted-fg);
  --hgx-gray:var(--brand); --hgx-sel:var(--brand-soft);
  background:transparent; color:var(--fg);
}

#page-hongguo .page.active{animation:none}


.hgx-head{display:flex;align-items:flex-start;justify-content:space-between;height:102px;
  padding-top:24px;box-sizing:border-box}

.hgx-title{margin:0;font-size:25px;line-height:1.22;font-weight:700;letter-spacing:-.02em;color:var(--fg)}

.hgx-desc{margin:6px 0 0;font-size:14px;color:var(--muted-fg)}

.hgx-head-r{display:flex;align-items:center;gap:22px;height:29px}

.hgx-link{border:0;background:none;padding:0;font:inherit;font-size:13px;color:var(--brand);cursor:pointer;white-space:nowrap}

.hgx-btn{height:29px;padding:0 12px;border-radius:8px;border:1px solid var(--border-strong);background:var(--raised);
  color:var(--fg-secondary);font-size:11px;cursor:pointer;white-space:nowrap;font-family:inherit}

.hgx-btn:hover{background:var(--raised);border-color:var(--border-strong)}

.hgx-btn-mini{margin-left:8px;height:20px;padding:0 8px;border-radius:6px;border:1px solid var(--border-strong);
  background:var(--raised);color:var(--fg-secondary);font-size:11px;cursor:pointer;white-space:nowrap;font-family:inherit}
.hgx-btn-mini:hover{border-color:var(--brand-border);color:var(--fg)}


.hgx-hero{min-height:88px;border-radius:var(--r-lg);border:1px solid var(--brand-border);background:#141414;display:flex;align-items:center;gap:13px;padding:16px 20px;position:relative;overflow:hidden;box-sizing:border-box}

.hgx-hero-mark{width:34px;height:34px;border-radius:var(--block-r);display:grid;place-items:center;font-size:0;color:transparent;background:var(--brand-grad);flex:none;position:relative;overflow:hidden}

.hgx-hero-mark::before{content:'';position:absolute;left:50%;top:8px;width:15px;height:15px;transform:translateX(-50%);
  background:#ffffff;border-radius:50% 50% 44% 44% / 46% 46% 54% 54%}

.hgx-hero-mark::after{content:'';position:absolute;left:50%;top:25px;width:9px;height:6px;transform:translateX(-50%);
  background:#ffffff;border-radius:0 0 50% 50% / 0 0 100% 100%}

.hgx-hero-txt{min-width:0;flex:1}

.hgx-hero-row{display:flex;align-items:center;gap:9px}

.hgx-hero-title{font-size:14px;font-weight:700;color:var(--fg);letter-spacing:-.01em}

.hgx-badge{display:inline-flex;align-items:center;height:20px;padding:0 8px;border-radius:var(--r-xs);font-size:11px;font-weight:600;background:var(--ok-soft);color:var(--ok);white-space:nowrap}

.hgx-badge.q{color:var(--brand-2);background:var(--border-strong)}

.hgx-hero .hg-tag{display:inline-flex;align-items:center;height:20px;padding:0 8px;border-radius:6px;
  font-size:11px;font-weight:600;background:var(--raised);color:var(--fg-secondary);white-space:nowrap}

.hgx-hero .hg-tag.on{color:var(--ok)}

.hgx-hero .hg-tag.off{color:var(--brand)}

.hgx-hero-sub{margin-top:6px;font-size:12px;color:var(--fg-secondary);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}

.hgx-hero-sw{display:flex;align-items:center;gap:9px;flex:none}

.hgx-sw-label{font-size:11px;color:var(--fg-secondary)}


.hgx-sw{position:relative;display:inline-block;width:38px;height:21px;flex:none;cursor:pointer}

.hgx-sw input{position:absolute;inset:0;margin:0;opacity:0;cursor:pointer;z-index:2}

.hgx-sw-track{position:absolute;inset:0;border-radius:999px;background:var(--border-strong);transition:background .16s}

.hgx-sw-track::after{content:"";position:absolute;left:2px;top:2px;width:17px;height:17px;border-radius:50%;
  background:var(--faint);transition:transform .16s,background .16s}

.hgx-sw input:checked + .hgx-sw-track{background:var(--brand)}

.hgx-sw input:checked + .hgx-sw-track::after{transform:translateX(17px);background:#ffffff}


#hgHint,#hgStLatency{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap}

#page-hongguo .hgx-field input,
#page-hongguo .hgx-select{
  width:100%;height:34px !important;box-sizing:border-box;margin-top:7px;
  border:1px solid var(--border-strong) !important;border-radius:8px !important;
  background:var(--subtle) !important;color:var(--fg) !important;
  font-size:12px !important;padding:0 11px !important;box-shadow:none !important;
}

#page-hongguo .hgx-select{
  appearance:none;-webkit-appearance:none;
  background-image:#141414;
  background-position:calc(100% - 17px) 15px,calc(100% - 12px) 15px;
  background-size:5px 5px,5px 5px;background-repeat:no-repeat;
}

#page-hongguo .hgx-num input{
  width:62px !important;height:30px !important;box-sizing:border-box;
  border:1px solid var(--border-strong) !important;border-radius:7px !important;
  background:var(--subtle) !important;color:var(--fg) !important;
  font-size:12px !important;padding:0 9px !important;box-shadow:none !important;
}

#page-hongguo .hgx-chip{
  display:inline-flex !important;align-items:center !important;justify-content:flex-start !important;
  gap:5px !important;height:24px !important;min-height:0 !important;
  padding:0 8px !important;border:1px solid var(--border-strong) !important;border-radius:6px !important;
  background:var(--raised) !important;color:var(--fg-secondary) !important;
  font-size:11px !important;font-weight:400 !important;line-height:1 !important;box-shadow:none !important;
}

#page-hongguo .hgx-chip{cursor:pointer !important;transition:border-color .15s,background .15s,color .15s}

#page-hongguo .hgx-chip.on{
  border-color:var(--ok-border) !important;background:var(--ok-soft) !important;color:var(--ok) !important;
}

#page-hongguo .hgx-chip.add{
  color:var(--brand) !important;border-color:var(--brand-border) !important;background:var(--brand-soft) !important;
}

#page-hongguo .hgx-seg button{
  height:var(--ctl-h-sm) !important;min-height:0 !important;padding:0 !important;width:57px !important;
  border:0 !important;border-left:1px solid var(--border) !important;border-radius:0 !important;
  background:var(--subtle) !important;color:var(--fg-secondary) !important;
  font-size:11px !important;font-weight:400 !important;line-height:1 !important;box-shadow:none !important;
}

#page-hongguo .hgx-seg button:first-child{border-left:0 !important}

#page-hongguo .hgx-seg button.on{
  background:var(--brand-soft) !important;border-color:var(--brand-border) !important;color:var(--brand) !important;font-weight:600 !important;
}

#page-hongguo .hgx-primary{
  width:100%;height:34px !important;min-height:0 !important;padding:0 !important;
  border:0 !important;border-radius:8px !important;
  color:#ffffff !important;font-size:12px !important;font-weight:600 !important;
  line-height:1 !important;
}

#page-hongguo .hgx-btn{
  height:29px !important;min-height:0 !important;padding:0 12px !important;
  border:1px solid var(--border-strong) !important;border-radius:8px !important;
  background:var(--panel) !important;color:var(--fg-secondary) !important;
  font-size:11px !important;font-weight:400 !important;line-height:1 !important;box-shadow:none !important;
}

#page-hongguo .hgx-link{
  height:auto !important;min-height:0 !important;padding:0 !important;
  border:0 !important;border-radius:0 !important;background:none !important;
  color:var(--brand) !important;font-size:13px !important;font-weight:400 !important;line-height:1.4 !important;box-shadow:none !important;
}

#page-hongguo .hgx-sw input{box-shadow:none !important}

#page-hongguo .hgx-score{font-size:14px;color:var(--brand);line-height:1.05;font-weight:700}

#page-hongguo .hgx-p-t{font-size:12px;bottom:48px;color:var(--fg-secondary);font-weight:600}

#page-hongguo .hgx-p-c{font-size:11px;bottom:26px;color:var(--muted-fg)}


/* ===== 42c. 红果页逐像素对齐（右侧媒体库设置卡纵向节奏） ===== */
#page-hongguo .hgx-card-title{font-size:14px}

#page-hongguo .hgx-k{font-size:12px;color:var(--fg-secondary);line-height:16px}

#page-hongguo .hgx-card-sub{font-size:11px}

#page-hongguo .hgx-field{margin-top:24px}

#page-hongguo .hgx-field:has(#hgSources){margin-top:19px}

#page-hongguo .hgx-d{margin-top:4px;font-size:11px;line-height:14px;color:var(--muted-fg)}

#page-hongguo .hgx-chips{margin-top:7px}

#page-hongguo .hgx-field input,
#page-hongguo .hgx-select{height:32px !important;margin-top:4px !important}

#page-hongguo .hgx-warn{margin-top:13px;height:32px}

#page-hongguo .hgx-primary{margin-top:16px !important}

#page-hongguo .hgx-col:last-child .hgx-card:first-child{padding-bottom:19px}

#page-hongguo .hgx-select{background-position:calc(100% - 17px) 14px,calc(100% - 12px) 14px}

#page-hongguo .hgx-posters{margin-top:46px}

#page-hongguo .hgx-poster{height:139px}


.hgx-grid{display:grid;grid-template-columns:minmax(0,1.9fr) minmax(0,1fr);gap:16px;margin-top:16px;align-items:start}

.hgx-col{display:flex;flex-direction:column;gap:17px;min-width:0}

.hgx-card{background:var(--panel);border:1px solid var(--border);border-radius:var(--card-r);padding:20px;box-sizing:border-box;box-shadow:var(--shadow-xs)}

.hgx-card-title{font-size:14px;font-weight:600;color:var(--fg);line-height:1.25;margin:0}

.hgx-card-sub{margin-top:5px;font-size:11px;color:var(--muted-fg)}


.hgx-kv{display:grid;grid-template-columns:repeat(3,1fr);gap:17px;margin-top:15px}

.hgx-cell{min-height:78px;box-sizing:border-box;border:1px solid var(--border);border-radius:var(--block-r);background:var(--subtle);padding:13px 15px}

.hgx-k{font-size:11px;color:var(--muted-fg);line-height:1.35}

.hgx-v{margin-top:9px;font-size:14px;font-weight:600;color:var(--fg);line-height:1.25;
  white-space:nowrap;overflow:hidden;text-overflow:ellipsis}

.hgx-v .hg-pill,.hgx-pill{display:inline-flex;align-items:center;height:24px;padding:0 10px;border-radius:7px;
  font-size:12px;font-weight:500;background:var(--border-strong);color:var(--fg-secondary)}

.hgx-v .hg-pill.on{background:var(--ok-soft);color:var(--ok)}

.hgx-v .hg-pill.off{background:var(--brand-soft);color:var(--brand)}


.hgx-rows{margin-top:14px}

.hgx-row{display:flex;align-items:center;justify-content:space-between;gap:16px;padding:13px 0;
  border-top:1px solid var(--border-soft)}

.hgx-row:first-child{border-top:0;padding-top:20px}

.hgx-row-t{font-size:13px;font-weight:500;color:var(--fg)}

.hgx-row-d{margin-top:4px;font-size:11px;color:var(--muted-fg)}

.hgx-seg{display:inline-flex;border:1px solid var(--border);border-radius:8px;overflow:hidden;flex:none}

.hgx-seg button{border:0;background:var(--subtle);color:var(--fg-secondary);font-size:11px;height:26px;padding:0;width:57px;
  cursor:pointer;border-left:1px solid var(--border-strong);font-family:inherit}

.hgx-seg button:first-child{border-left:0}

.hgx-seg button.on{background:var(--raised);color:var(--fg);font-weight:600}

.hgx-native{display:none}

.hgx-num{display:inline-flex;align-items:center;gap:7px;flex:none}

.hgx-num input{width:62px;height:30px;box-sizing:border-box;border:1px solid var(--border-strong);background:var(--subtle);
  border-radius:7px;color:var(--fg);font-size:12px;padding:0 9px}

.hgx-num span{font-size:11px;color:var(--muted-fg)}

/* 「服务端转码」参数区：窄卡片里两列网格，输入在上、名字在下，不会挤散 */
.hgx-numgrid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px 12px;margin-top:8px}
.hgx-numbox{display:flex;flex-direction:column;gap:4px;min-width:0}
.hgx-numbox span{font-size:11px;color:var(--muted-fg);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.hgx-numbox input,.hgx-numbox select{width:100%;height:30px;box-sizing:border-box;font-size:12px}
/* 总开关关掉时整块压暗、不可点：一眼看出没在用 */
#hgTransBody.hgx-off{opacity:.42;filter:grayscale(1)}
#hgTransBody.hgx-off input,#hgTransBody.hgx-off select,#hgTransBody.hgx-off label{pointer-events:none}


.hgx-field{margin-top:22px}

.hgx-field input,.hgx-select{width:100%;height:34px;box-sizing:border-box;margin-top:7px;
  border:1px solid var(--border-strong);background:var(--subtle);border-radius:8px;color:var(--fg);font-size:12px;
  padding:0 11px;font-family:inherit}

.hgx-d{margin-top:7px;font-size:11px;color:var(--muted-fg)}

.hgx-chips{display:flex;flex-wrap:nowrap;gap:7px;margin-top:8px;overflow:hidden}

.hgx-chip{display:inline-flex;align-items:center;gap:5px;height:24px;padding:0 8px;border-radius:6px;
  border:1px solid var(--border-strong);background:var(--raised);color:var(--fg-secondary);font-size:11px;cursor:pointer;
  white-space:nowrap;font-family:inherit}

.hgx-chip i{font-style:normal;font-size:11px;color:var(--faint)}

.hgx-chip.add{color:var(--brand);border-color:var(--brand-border);background:var(--brand-soft)}

.hgx-warn{display:flex;align-items:center;gap:7px;height:32px;box-sizing:border-box;margin-top:13px;
  padding:0 11px;border-radius:8px;border:0;background:var(--err-soft);color:var(--err);
  font-size:11px;overflow:hidden;white-space:nowrap}

.hgx-warn-ico{display:inline-flex;align-items:center;justify-content:center;width:13px;height:13px;flex:none;
  box-sizing:border-box;border:1.2px solid var(--err);border-radius:50%;font-size:11px;line-height:1;
  font-weight:700;color:var(--err)}

.hgx-primary{width:100%;height:34px;margin-top:21px;border:0;border-radius:8px;background:var(--brand);
  color:#ffffff;font-size:12px;font-weight:600;cursor:pointer;font-family:inherit}

.hgx-primary:hover{filter:brightness(1.06)}


.hgx-posters{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:16px;margin-top:19px}

.hgx-poster{position:relative;height:139px;box-sizing:border-box;border:1px solid var(--border);border-radius:10px;
  background:var(--subtle);overflow:hidden;padding:0 13px}

.hgx-poster::after{display:none}

.hgx-score{font-size:14px;font-weight:700;color:var(--brand-soft);line-height:1.05;letter-spacing:-.02em;margin:0}

.hgx-p-t{position:absolute;left:13px;bottom:48px;font-size:12px;font-weight:600;color:var(--fg-secondary);white-space:nowrap;
  overflow:hidden;text-overflow:ellipsis;max-width:calc(100% - 26px)}

.hgx-p-c{position:absolute;left:13px;bottom:26px;font-size:11px;color:var(--muted-fg)}
@media (max-width:1100px){.hgx-grid{grid-template-columns:minmax(0,1fr)}}

/* ============================================================
   媒体库页 · 设计稿复刻（前缀 lp-，全部限定在 #page-library 内）
   语言：编辑风页头（eyebrow/大标题/统计副标题）+ 胶囊分栏 +
        细线表格（表头下深色 hairline）+ 黑白徽章 + 分页
   ============================================================ */
#page-library{padding-bottom:8px}
#page-library .lp-head{display:flex;align-items:flex-start;justify-content:space-between;gap:16px;padding:4px 0 14px}
#page-library .lp-eyebrow{font-size:11px;letter-spacing:.16em;color:var(--faint);font-weight:600}
#page-library .lp-title{font-size:27px;line-height:1.15;font-weight:700;color:var(--fg);margin:7px 0 6px;letter-spacing:-.015em}
#page-library .lp-sub{font-size:13px;color:var(--muted-fg);margin:0}
#page-library .lp-sub b{font-weight:600;color:var(--fg-secondary)}
#page-library .lp-head-r{display:flex;gap:8px;flex-shrink:0;padding-top:26px}
#page-library .lp-btn{height:34px;padding:0 14px;border-radius:8px;border:1px solid var(--border);background:var(--panel);color:var(--fg-secondary);font-size:13px;font-weight:500;cursor:pointer;display:inline-flex;align-items:center;justify-content:center;gap:6px;transition:background .15s,border-color .15s,color .15s;white-space:nowrap}
#page-library .lp-btn:hover{border-color:var(--border-strong);background:var(--hover)}
#page-library .lp-btn:disabled{opacity:.55;cursor:default}
#page-library .lp-btn-dark{background:var(--primary);border-color:var(--primary);color:var(--primary-fg)}
#page-library .lp-btn-dark:hover{background:var(--primary-hover);border-color:var(--primary-hover);color:var(--primary-fg)}
#page-library .lp-toolbar{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;padding:2px 0 12px}
#page-library .lp-tabs{display:flex;gap:4px}
#page-library .lp-tab{height:30px;padding:0 12px;border:1px solid transparent;border-radius:999px;background:transparent;color:var(--muted-fg);font-size:13px;cursor:pointer;display:inline-flex;align-items:center;gap:6px;transition:background .15s,color .15s}
#page-library .lp-tab:hover{background:var(--hover);color:var(--fg-secondary)}
#page-library .lp-tab.is-on{background:var(--brand-soft);border-color:var(--brand-border);color:var(--brand)}
#page-library .lp-tab em{font-style:normal;font-size:12px;opacity:.62}
#page-library .lp-tools{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
#page-library .lp-search{display:inline-flex;align-items:center;gap:7px;height:34px;padding:0 12px;border:1px solid var(--border);border-radius:8px;background:var(--panel);min-width:214px}
#page-library .lp-search svg{width:14px;height:14px;color:var(--faint);flex-shrink:0}
#page-library .lp-search input{border:0;outline:0;background:transparent;font-size:13px;color:var(--fg);width:100%;padding:0;height:auto}
#page-library .lp-search input::placeholder{color:var(--faint)}
#page-library .lp-seg{display:inline-flex;align-items:center;gap:4px}
#page-library .lp-seg button{height:34px;padding:0 12px;border-radius:8px;border:1px solid var(--border);background:var(--panel);color:var(--muted-fg);font-size:13px;cursor:pointer}
#page-library .lp-seg button:hover{background:var(--hover);color:var(--fg-secondary)}
#page-library .lp-seg button.is-on{background:var(--brand-soft);border-color:var(--brand-border);color:var(--brand)}
#page-library .lp-tablewrap{border:1px solid var(--border);border-radius:12px;background:var(--panel);overflow:hidden}
#page-library table.lp-table{width:100%;border-collapse:collapse;table-layout:fixed}
#page-library .lp-table th{text-align:left;font-size:12px;font-weight:500;letter-spacing:.03em;color:var(--muted-fg);padding:13px 16px;border-bottom:1px solid var(--fg);background:var(--panel);white-space:nowrap}
#page-library .lp-table th.c-act,#page-library .lp-table td.c-act{text-align:right}
#page-library .lp-table td{padding:14px 16px;border-bottom:1px solid var(--border-soft);font-size:13px;color:var(--fg-secondary);vertical-align:middle}
#page-library .lp-table tr:last-child td{border-bottom:0}
#page-library .lp-table tbody tr:hover{background:var(--subtle)}
#page-library .lp-name{display:flex;flex-direction:column;gap:2px;min-width:0}
#page-library .lp-name b{font-weight:600;color:var(--fg);font-size:14px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
#page-library .lp-name span{font-size:12px;color:var(--faint);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
#page-library .lp-num{font-variant-numeric:tabular-nums;color:var(--fg)}
#page-library .lp-state{display:inline-flex;align-items:center;gap:10px;white-space:nowrap}
#page-library .lp-badge{display:inline-flex;align-items:center;gap:6px;height:24px;padding:0 9px;border-radius:6px;font-size:12px;border:1px solid var(--border);background:var(--hover);color:var(--fg-secondary);white-space:nowrap}
#page-library .lp-badge i{width:6px;height:6px;border-radius:50%;background:var(--faint);flex-shrink:0}
#page-library .lp-badge.on{background:var(--brand-soft);border-color:var(--brand-border);color:var(--brand)}
#page-library .lp-badge.on i{background:var(--ok)}
#page-library .lp-badge.syncing{border-color:var(--accent-border);background:var(--accent-soft);color:var(--accent)}
#page-library .lp-badge.syncing i{background:var(--accent)}
#page-library .lp-badge.timeout{border-color:var(--err-border);background:var(--err-soft);color:var(--err)}
#page-library .lp-badge.timeout i{background:var(--err)}
#page-library .lp-badge.off{color:var(--muted-fg)}
#page-library .lp-act{display:inline-flex;align-items:center;gap:14px;justify-content:flex-end}
#page-library .lp-link{border:0;background:transparent;padding:0;font-size:13px;color:var(--fg);cursor:pointer;font-weight:500}
#page-library .lp-link:hover{text-decoration:underline}
#page-library .lp-link.mute{color:var(--muted-fg);font-weight:400}
#page-library .lp-empty{padding:44px 16px;text-align:center;color:var(--faint);font-size:13px}
#page-library .lp-pager{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:12px 16px;border-top:1px solid var(--border-soft);font-size:12px;color:var(--muted-fg)}
#page-library .lp-pages{display:flex;gap:6px}
#page-library .lp-pages button{min-width:28px;height:28px;padding:0 8px;border-radius:6px;border:1px solid var(--border);background:var(--panel);font-size:12px;color:var(--fg-secondary);cursor:pointer}
#page-library .lp-pages button:hover:not(:disabled){background:var(--hover)}
#page-library .lp-pages button.is-on{background:var(--brand-soft);border-color:var(--brand-border);color:var(--brand)}
#page-library .lp-pages button:disabled{opacity:.4;cursor:default}
#page-library .lp-config{margin-top:24px;padding-top:18px;border-top:1px solid var(--border)}
#page-library .lp-config-h{font-size:12px;letter-spacing:.08em;color:var(--faint);font-weight:600;margin-bottom:12px}
@media(max-width:820px){
  #page-library .lp-head{flex-direction:column;gap:6px}
  #page-library .lp-head-r{padding-top:0}
  #page-library .lp-head-r .lp-btn{flex:1}
  #page-library .lp-table th:nth-child(2),#page-library .lp-table td:nth-child(2){display:none}
  #page-library .lp-table th,#page-library .lp-table td{padding:11px 10px}
  #page-library .lp-tools{width:100%}
  #page-library .lp-search{flex:1;min-width:0}
  #page-library .lp-seg button{padding:0 8px;font-size:12px}
}

/* ============================================================
   媒体库页 · 一页四分区（库列表 / 在线库配置 / 显示与排序 / 观看权限）
   全部限定在 #page-library 内，只使用 :root 设计令牌
   ============================================================ */
#page-library .lv-seg{display:inline-flex;flex-wrap:wrap;gap:2px;padding:3px;margin:2px 0 16px;background:var(--raised);border:1px solid var(--border);border-radius:var(--r-md)}
#page-library .lv-seg button{height:30px;padding:0 14px;border:0;border-radius:var(--r-sm);background:transparent;color:var(--muted-fg);font-size:12.5px;font-weight:600;cursor:pointer;transition:background .15s,color .15s}
#page-library .lv-seg button:hover{background:var(--hover);color:var(--fg)}
#page-library .lv-seg button.on{background:var(--panel);color:var(--fg);box-shadow:0 0 0 1px var(--border),var(--shadow-xs)}
#page-library .lv-view[hidden]{display:none}
#page-library .lv-cfg{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px;align-items:stretch}
#page-library .lv-card{display:flex;flex-direction:column;gap:11px}
#page-library .lv-card .lib-grid{margin:0}
#page-library .lv-card-h{display:flex;align-items:center;gap:8px}
#page-library .lv-card-h .t{font-size:13.5px;font-weight:700;color:var(--fg)}
#page-library .lv-card-h .grow{flex:1}
#page-library .lv-desc{margin:0;font-size:12.5px;line-height:1.62;color:var(--muted-fg)}
#page-library .lv-desc strong{color:var(--fg-secondary);font-weight:600}
#page-library .lv-key{display:flex;align-items:center;gap:8px;margin:0;padding:8px 10px;background:var(--subtle);border:1px solid var(--border-soft);border-radius:var(--r-sm);font-size:12.5px;color:var(--fg-secondary)}
#page-library .lv-key .k{color:var(--muted-fg);white-space:nowrap}
#page-library .lv-key .v{margin-left:auto;font-weight:600;color:var(--fg);text-align:right}
#page-library .lv-key input[type=number]{width:66px;height:28px;margin-left:auto;padding:0 8px;border:1px solid var(--border-strong);border-radius:var(--r-xs);background:var(--panel);color:var(--fg);font-size:12.5px;text-align:center}
#page-library .lv-tag{display:inline-flex;align-items:center;height:20px;padding:0 8px;border-radius:var(--r-xs);border:1px solid var(--border);background:var(--subtle);color:var(--faint);font-size:11px;font-weight:600;white-space:nowrap}
#page-library .lv-tag.on{background:var(--ok-soft);border-color:var(--ok-border);color:var(--ok)}
#page-library .lv-tag.off{background:var(--subtle);border-color:var(--border);color:var(--faint)}
#page-library .lv-inline{display:inline-flex;align-items:center;gap:7px;margin:0;font-size:12.5px;color:var(--fg-secondary);cursor:pointer;white-space:nowrap}
#page-library .lv-inline input[type=checkbox]{width:15px;height:15px;margin:0;accent-color:var(--brand);cursor:pointer}
#page-library .lv-inline select{height:28px;padding:0 8px;border:1px solid var(--border-strong);border-radius:var(--r-xs);background:var(--panel);color:var(--fg);font-size:12.5px}
#page-library .lv-foot{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-top:auto;padding-top:2px}
#page-library .lv-foot .grow{flex:1}
#page-library .lv-note{margin:0;font-size:11.5px;line-height:1.62;color:var(--faint)}
#page-library .lv-bar{display:flex;align-items:center;gap:10px;flex-wrap:wrap;padding-bottom:12px;margin-bottom:12px;border-bottom:1px solid var(--border-soft)}
#page-library .lv-bar .t{font-size:11.5px;font-weight:600;letter-spacing:.06em;color:var(--muted-fg);white-space:nowrap}
#page-library .lv-bar .grow{flex:1}
#page-library .lv-bar select{height:30px;padding:0 8px;border:1px solid var(--border-strong);border-radius:var(--r-sm);background:var(--panel);color:var(--fg);font-size:12.5px;cursor:pointer}
#page-library #libManage{max-height:none!important}
#page-library .lv-list{display:grid;gap:6px}
#page-library .lv-row{display:flex;align-items:center;gap:10px;padding:8px 10px;border:1px solid var(--border-soft);border-radius:var(--r-sm);background:var(--panel);transition:border-color .15s,background .15s}
#page-library .lv-row:hover{border-color:var(--border-strong);background:var(--subtle)}
#page-library .lv-row.dragging{opacity:.45}
#page-library .lv-row.over{border-color:var(--accent-border);background:var(--accent-soft)}
#page-library .lv-row .ic{width:20px;height:20px;display:grid;place-items:center;flex-shrink:0;color:var(--muted-fg)}
#page-library .lv-row .ic svg{width:14px;height:14px}
#page-library .lv-row .nm{flex:1;min-width:0;font-size:13px;color:var(--fg);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
#page-library .lv-grip{width:20px;height:22px;flex-shrink:0;display:grid;place-items:center;padding:0;border:0;border-radius:var(--r-xs);background:transparent;color:var(--faint);font-size:11px;line-height:1;letter-spacing:-1px;cursor:grab}
#page-library .lv-grip:hover{background:var(--hover);color:var(--fg-secondary)}
#page-library .lv-grip:active{cursor:grabbing}
#page-library .lv-sw{width:34px;height:19px;flex-shrink:0;padding:0;border:0;border-radius:999px;background:var(--border-strong);position:relative;cursor:pointer;transition:background .16s}
#page-library .lv-sw::after{content:"";position:absolute;top:2px;left:2px;width:15px;height:15px;border-radius:50%;background:var(--panel);box-shadow:var(--shadow-xs);transition:left .16s,right .16s}
#page-library .lv-sw.on{background:var(--brand)}
#page-library .lv-sw.on::after{left:auto;right:2px}
#page-library .lp-dash{color:var(--faint)}
#page-library .lv-empty{padding:28px 16px;text-align:center;font-size:12.5px;color:var(--faint)}
#page-library .lv-acl-title{font-size:13.5px;font-weight:700;color:var(--fg);margin:0 0 6px}
#page-library .lv-acl-desc{margin:0 0 12px}
#page-library .lv-acl-card .lv-acl-desc{margin:0 0 9px}
#page-library .lv-acl-card[data-admin="1"] .lv-acl-item input[type=checkbox]:disabled{opacity:1}
#page-library .lv-acl-list{display:flex;flex-direction:column;gap:10px}
#page-library .lv-acl-card{border:1px solid var(--border-soft);border-radius:var(--r-sm);background:var(--panel);padding:12px 14px;transition:border-color .15s,background .15s}
#page-library .lv-acl-card:hover{border-color:var(--border-strong);background:var(--subtle)}
#page-library .lv-acl-h{display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin:0 0 10px}
#page-library .lv-acl-h .nm{font-size:13px;font-weight:600;color:var(--fg)}
#page-library .lv-acl-h .u-sub{font-size:11.5px;font-weight:400;color:var(--faint)}
#page-library .lv-acl-h .grow{flex:1}
#page-library .lv-acl-body{display:flex;flex-wrap:wrap;gap:8px 16px;transition:opacity .15s}
#page-library .lv-acl-body.is-free{opacity:.45}
#page-library .lv-acl-item{display:inline-flex;align-items:center;gap:6px;margin:0;font-size:12.5px;color:var(--fg-secondary);white-space:nowrap;cursor:pointer}
#page-library .lv-acl-item input[type=checkbox]{width:15px;height:15px;margin:0;accent-color:var(--brand);cursor:pointer}
#page-library .lv-acl-item input[type=checkbox]:disabled{cursor:default;opacity:.55}
#page-library .lv-acl-foot{display:flex;align-items:center;gap:10px;margin-top:10px}
#page-library .lv-acl-foot .grow{flex:1}
#page-library .lv-modal{position:fixed;inset:0;z-index:90;display:flex;align-items:center;justify-content:center;padding:24px}
#page-library .lv-modal[hidden]{display:none}
#page-library .lv-mask{position:absolute;inset:0;background:var(--fg);opacity:.42}
#page-library .lv-box{position:relative;width:min(620px,100%);max-height:calc(100vh - 72px);overflow:auto;background:var(--panel);border:1px solid var(--border);border-radius:var(--r-lg);box-shadow:var(--shadow-lg)}
#page-library .lv-box-h{position:sticky;top:0;z-index:1;display:flex;align-items:center;gap:10px;padding:14px 16px;background:var(--panel);border-bottom:1px solid var(--border-soft)}
#page-library .lv-box-h .t{font-size:13.5px;font-weight:700;color:var(--fg)}
#page-library .lv-box-h .grow{flex:1}
#page-library .lv-x{width:26px;height:26px;padding:0;border:1px solid var(--border);border-radius:var(--r-xs);background:var(--panel);color:var(--muted-fg);font-size:15px;line-height:1;cursor:pointer}
#page-library .lv-x:hover{background:var(--hover);color:var(--fg)}
#page-library .lv-box-b{display:flex;flex-direction:column;gap:12px;padding:16px}
#page-library .lv-form{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px}
#page-library .lv-form .field{margin:0;min-width:0}
#page-library .lv-form .field input,#page-library .lv-form .field select{width:100%}
#page-library .lv-divide{height:1px;background:var(--border-soft);margin:2px 0}
@media(max-width:1180px){#page-library .lv-cfg{grid-template-columns:1fr}}
@media(max-width:760px){#page-library .lv-form{grid-template-columns:1fr}#page-library .lv-seg button{padding:0 10px}}

/* ===== 43. 全局 UI 统一层 v1（品牌收敛 · 页头统一 · 视觉强化） ===== */
:root{
  --brand:#787878; --brand-2:#9d9d9d; --brand-soft:rgba(120,120,120,.09); --brand-border:rgba(120,120,120,.26);
  --brand-grad:#141414;
  --shadow-hover:0 10px 28px rgba(9,9,9,.10),0 2px 6px rgba(9,9,9,.05);
  --radius:var(--r-lg);
}
[data-theme="dark"]{
  --brand:#828282; --brand-2:#acacac; --brand-soft:rgba(130,130,130,.14); --brand-border:rgba(130,130,130,.30);
  --shadow-hover:0 12px 30px rgba(0,0,0,.55),0 2px 8px rgba(0,0,0,.4);
}
/* 概览页暖灰米色收敛到中性令牌 */
html:not([data-theme="dark"]) #page-overview{--ov-bg:#ffffff;--ov-card:#ffffff;--ov-card-hi:#fafafa;
  --ov-line:#e7e7e7;--ov-sep:#f0f0f0;--ov-ghost-bg:#ffffff;--ov-ghost-bd:#e1e1e1;--ov-fg:#181818;--ov-fg2:#535353}
html[data-theme="dark"] #page-overview{--ov-card-hi:#161616}

/* 顶栏毛玻璃 */
.topbar{backdrop-filter:saturate(180%) blur(14px);-webkit-backdrop-filter:saturate(180%) blur(14px);
  background:rgba(255,255,255,.96)!important;border-bottom:1px solid var(--border)!important}
[data-theme="dark"] .topbar{background:rgba(12,12,12,.96)!important}

/* 侧栏激活态：品牌色左指示条 */
.nav-item{position:relative}
.nav-item.active::before{content:"";position:absolute;left:0;top:50%;transform:translateY(-50%);
  width:3px;height:16px;border-radius:0 3px 3px 0;background:var(--brand)!important;display:block!important}
.brand-mark{background:var(--brand-grad)!important;color:#ffffff!important;border:none!important;
  box-shadow:0 2px 8px rgba(120,120,120,.28)!important}

/* 统一页头：概览 / 媒体库 / 红果 */
#page-overview .ov-head,#page-library .lp-head,#page-hongguo .hgx-head{
  display:flex!important;align-items:flex-end!important;justify-content:space-between!important;
  gap:24px!important;padding-bottom:16px!important;margin-bottom:24px!important;
  border-bottom:1px solid var(--border)!important;flex-direction:row!important}
#page-overview h2.ov-title,#page-library h1.lp-title,#page-hongguo h1.hgx-title,
.page-head h2.page-title{
  margin:0!important;font-size:25px!important;line-height:1.2!important;font-weight:700!important;
  letter-spacing:-.03em!important;color:var(--fg)!important;display:flex!important;align-items:center!important;gap:11px!important}
#page-overview h2.ov-title::before,#page-library h1.lp-title::before,#page-hongguo h1.hgx-title::before{
  content:"";width:4px;height:22px;border-radius:2px;background:var(--brand-grad);
  flex:none;box-shadow:0 0 0 1px rgba(120,120,120,.12)}
#page-overview .ov-desc,#page-library .lp-desc,#page-library .lp-sub,#page-hongguo .hgx-desc{
  margin:7px 0 0!important;font-size:13px!important;line-height:1.5!important;
  color:var(--muted-fg)!important;font-weight:400!important}
#page-hongguo .hgx-head-l{display:flex;flex-direction:column;min-width:0}
#page-hongguo .hgx-head-r{display:flex;align-items:center;gap:10px;flex:none}

/* 主按钮统一品牌色 */
.hgx-primary,.hgx-btn.hgx-primary{background:var(--brand-grad)!important;border:none!important;color:#ffffff!important;
  box-shadow:0 2px 10px rgba(120,120,120,.28)!important}
.btn.primary,button.primary{background:var(--brand)!important;border-color:var(--brand)!important;color:#ffffff!important}

/* 卡片交互统一 */
#page-overview .ov-card,#page-hongguo .hgx-card,#page-library .lp-card{
  transition:box-shadow .22s var(--ease),transform .22s var(--ease),border-color .22s var(--ease)}
#page-overview .ov-card:hover,#page-hongguo .hgx-card:hover{box-shadow:var(--shadow-hover)!important;
  transform:translateY(-1px);border-color:var(--brand-border)!important}

/* 红果页内深色面板：白底 shell 下补充圆角与描边收敛 */
#page-hongguo .hgx-card{border-radius:14px!important;overflow:hidden}
#page-hongguo .hgx-hero{border-radius:14px!important}
#page-hongguo .hgx-grid{gap:16px!important}


/* ===== 44. 深色主题适配：媒体库 / 概览 硬编码浅色收敛到令牌 ===== */
[data-theme="dark"] #page-library .lp-tablewrap{border-color:var(--border)!important;background:var(--panel)!important}
[data-theme="dark"] #page-library .lp-table th{background:var(--panel)!important;color:var(--muted-fg)!important;border-bottom-color:var(--border-strong)!important}
[data-theme="dark"] #page-library .lp-table td{color:var(--fg-secondary)!important;border-bottom-color:var(--border)!important}
[data-theme="dark"] #page-library .lp-table tr:hover td{background:var(--subtle)!important}
[data-theme="dark"] #page-library .lp-title,[data-theme="dark"] #page-library .lp-cell-t{color:var(--fg)!important}
[data-theme="dark"] #page-library .lp-sub,[data-theme="dark"] #page-library .lp-eyebrow,[data-theme="dark"] #page-library .lp-cell-d{color:var(--muted-fg)!important}
[data-theme="dark"] #page-library .lp-sub b{color:var(--fg-secondary)!important}
[data-theme="dark"] #page-library .lp-btn{background:var(--panel)!important;border-color:var(--border)!important;color:var(--fg-secondary)!important}
[data-theme="dark"] #page-library .lp-btn:hover{background:var(--hover)!important;border-color:var(--border-strong)!important}
[data-theme="dark"] #page-library .lp-btn-dark{background:var(--brand-grad)!important;border-color:transparent!important;color:#ffffff!important;box-shadow:0 1px 2px rgba(100,100,100,.18),0 6px 16px -10px rgba(100,100,100,.55)!important}
[data-theme="dark"] #page-library .lp-tab{color:var(--muted-fg)!important}
[data-theme="dark"] #page-library .lp-tab:hover{background:var(--hover)!important;color:var(--fg)!important}
[data-theme="dark"] #page-library .lp-tab.is-on{background:var(--brand-soft)!important;border-color:var(--brand-border)!important;color:var(--brand)!important}
[data-theme="dark"] #page-library input,[data-theme="dark"] #page-library select,[data-theme="dark"] #page-library textarea{
  background:var(--raised)!important;border-color:var(--border)!important;color:var(--fg)!important}
[data-theme="dark"] #page-library input::placeholder{color:var(--faint)!important}
[data-theme="dark"] #page-library [style*="background:#ffffff"],[data-theme="dark"] #page-library [style*="background: #ffffff"],
[data-theme="dark"] #page-library [style*="background:#ffffff"],[data-theme="dark"] #page-library [style*="background:white"]{
  background:var(--panel)!important}
[data-theme="dark"] #page-library [style*="color:#181818"],[data-theme="dark"] #page-library [style*="color:#404040"]{color:var(--fg)!important}
[data-theme="dark"] #page-library [style*="color:#8f8f8f"],[data-theme="dark"] #page-library [style*="color:#727272"]{color:var(--muted-fg)!important}
/* 深色：表格操作按钮 / 分隔线 / 名称次级文字 修复对比度 */
[data-theme="dark"] #page-library .lp-link{color:var(--fg-secondary)!important}
[data-theme="dark"] #page-library .lp-link:hover{color:var(--brand)!important}
[data-theme="dark"] #page-library .lp-table td,[data-theme="dark"] #page-library .lp-table th{
  border-right-color:var(--border)!important;border-bottom-color:var(--border)!important}
[data-theme="dark"] #page-library .lp-name b{color:var(--fg)!important}
[data-theme="dark"] #page-library .lp-name span{color:var(--muted-fg)!important}
[data-theme="dark"] #page-library input::placeholder,[data-theme="dark"] #page-library textarea::placeholder{color:#a2a2a2!important}
/* 概览深色 */
[data-theme="dark"] #page-overview .ov-card{background:var(--panel)!important;border-color:var(--border)!important}
[data-theme="dark"] #page-overview [style*="background:#ffffff"],[data-theme="dark"] #page-overview [style*="background: #ffffff"]{background:var(--panel)!important}

/* ============================================================
   46. 全站视觉统一协调层（Unify Layer）
   背景：多轮迭代后残留 4 套主色（蓝 #606060 / 玫瑰 #7e7e7e /
         酒红 #575757 / 橙红 #787878）、7 种控件高度、9 种圆角、
         以及 10/10.5/11/11.5/12/12.5/13 等碎片字阶，导致页面之间不协调。
   策略：令牌收敛 + 组件收口，不改 HTML 结构，全部为覆盖式声明。
   ============================================================ */

/* ---------- 46.1 单一主色体系：品牌红 ---------- */
:root,
:root:not([data-theme="dark"]){
  --brand:#646464 !important;
  --brand-2:#858585 !important;
  --brand-soft:rgba(100,100,100,.08) !important;
  --brand-border:rgba(100,100,100,.26) !important;
  --brand-grad:#141414 !important;
  --accent:var(--brand) !important;
  --accent-soft:var(--brand-soft) !important;
  --accent-border:var(--brand-border) !important;
  --focus:rgba(100,100,100,.34) !important;
  --ring:rgba(100,100,100,.13) !important;
  --hg:var(--brand) !important;
  --hg-soft:var(--brand-soft) !important;
  --hg-border:var(--brand-border) !important;
  --primary:#181818 !important;
  --primary-fg:#fafafa !important;
}
[data-theme="dark"],
html[data-theme="dark"]{
  --brand:#808080 !important;
  --brand-2:#a1a1a1 !important;
  --brand-soft:rgba(128,128,128,.14) !important;
  --brand-border:rgba(128,128,128,.30) !important;
  --brand-grad:#141414 !important;
  --accent:var(--brand) !important;
  --accent-soft:var(--brand-soft) !important;
  --accent-border:var(--brand-border) !important;
  --focus:rgba(128,128,128,.44) !important;
  --ring:rgba(128,128,128,.18) !important;
  --hg:var(--brand) !important;
  --hg-soft:var(--brand-soft) !important;
  --hg-border:var(--brand-border) !important;
  --primary:#fafafa !important;
  --primary-fg:#181818 !important;
}
:root{
  /* 尺寸阶梯 */
  --ctl-h:34px;
  --ctl-h-sm:28px;
  --ctl-r:8px;
  --block-r:10px;
  --card-r:12px;
  --r-lg:12px;
  --r-md:10px;
  --r-xl:14px;
  --ctl-gap:8px;
}

/* ---------- 46.2 文本基线：消灭碎片字号 ---------- */
body{ -webkit-font-smoothing:antialiased; -moz-osx-font-smoothing:grayscale;
  text-rendering:optimizeLegibility; }
.main :is(small,.text-xs,.xs,.hint-xs){ font-size:11px !important; }

/* ---------- 46.3 按钮族收口 ---------- */
.btn,.btn.small,button.small,.hgx-btn,.hgx-primary,.lp-btn,.lp-btn-dark{
  border-radius:var(--ctl-r) !important;
  font-weight:500 !important;
  letter-spacing:0 !important;
  transition:background .16s var(--ease),border-color .16s var(--ease),
             color .16s var(--ease),box-shadow .16s var(--ease),
             transform .12s var(--ease) !important;
}
.btn,.hgx-btn,.lp-btn{ height:var(--ctl-h) !important; padding:0 14px !important; font-size:13px !important; }
.btn.small,button.small{ height:var(--ctl-h-sm) !important; padding:0 11px !important; font-size:12px !important; }
.hgx-primary{ height:var(--ctl-h) !important; font-size:13px !important; font-weight:600 !important; }
/* 主按钮统一品牌红渐变 */
.btn.primary,button.primary,.hgx-primary,.lp-btn-dark{
  background:var(--brand-grad) !important;
  border:1px solid transparent !important;
  color:#ffffff !important;
  box-shadow:0 1px 2px rgba(100,100,100,.18),0 6px 16px -10px rgba(100,100,100,.55) !important;
}
.btn.primary:hover,button.primary:hover,.hgx-primary:hover,.lp-btn-dark:hover{
  filter:brightness(1.06) !important;
  box-shadow:0 2px 6px rgba(100,100,100,.26),0 10px 22px -12px rgba(100,100,100,.65) !important;
}
.btn.primary:active,button.primary:active,.hgx-primary:active{ transform:translateY(.5px) !important; }
/* 次按钮统一：面板底 + 细边 */
.btn,.hgx-btn,.lp-btn{
  background:var(--panel) !important;
  border:1px solid var(--border) !important;
  color:var(--fg-secondary) !important;
}
.btn:hover,.hgx-btn:hover,.lp-btn:hover{
  background:var(--hover) !important;
  border-color:var(--brand-border) !important;
  color:var(--fg) !important;
}
.btn.ghost,.btn.ghost:hover{ border-color:var(--border) !important; color:var(--fg-secondary) !important; }
.btn.danger,button.danger{ border-color:var(--err-border) !important; color:var(--err) !important; background:var(--panel) !important; }
.btn.danger:hover,button.danger:hover{ background:var(--err-soft) !important; border-color:var(--err) !important; }
/* 文字型链接按钮保持无底 */
.hgx-link,.btn.link{ height:auto !important; padding:0 !important; border:0 !important;
  background:none !important; color:var(--brand) !important; box-shadow:none !important; font-weight:500 !important; }
.hgx-link:hover,.btn.link:hover{ filter:brightness(1.1) !important; color:var(--brand) !important; }

/* ---------- 46.4 输入族收口 ---------- */
input:not([type=checkbox]):not([type=radio]):not([type=range]),
select,textarea,.input{
  border-radius:var(--ctl-r) !important;
  font-family:inherit !important;
  font-size:13px !important;
  transition:border-color .16s var(--ease),box-shadow .16s var(--ease),background .16s var(--ease) !important;
}
input:not([type=checkbox]):not([type=radio]):not([type=range]),select,.input{
  height:var(--ctl-h) !important;
  min-height:var(--ctl-h) !important;
  box-sizing:border-box !important;
  padding:0 11px !important;
  background:var(--panel) !important;
  border:1px solid var(--border-strong) !important;
  color:var(--fg) !important;
  box-shadow:none !important;
}
textarea{ padding:9px 11px !important; background:var(--panel) !important;
  border:1px solid var(--border-strong) !important; color:var(--fg) !important; line-height:1.6 !important; }
input:not([type=checkbox]):not([type=radio]):hover,select:hover,textarea:hover,.input:hover{
  border-color:var(--border-strong) !important; }
input:not([type=checkbox]):not([type=radio]):focus,select:focus,textarea:focus,.input:focus{
  outline:none !important;
  border-color:var(--brand) !important;
  box-shadow:0 0 0 3px var(--ring) !important;
}
::placeholder{ color:var(--faint) !important; }
/* 统一焦点环：所有可交互元素 */
a:focus-visible,button:focus-visible,[role="button"]:focus-visible,
.chip:focus-visible,.hgx-chip:focus-visible,.lp-tab:focus-visible{
  outline:none !important;
  box-shadow:0 0 0 3px var(--ring) !important;
}

/* ---------- 46.5 卡片族收口 ---------- */
.card,.hgx-card,.lp-card,.ov-card{
  border-radius:var(--card-r) !important;
  border:1px solid var(--border) !important;
  padding:20px !important;
  box-shadow:var(--shadow-xs) !important;
  transition:border-color .18s var(--ease),box-shadow .18s var(--ease) !important;
}
.card:hover,.hgx-card:hover{ border-color:var(--border-strong) !important; }
.card-title,.hgx-card-title,.lp-cell-t{
  font-size:14px !important; font-weight:600 !important; letter-spacing:-.01em !important;
  color:var(--fg) !important; line-height:1.35 !important;
}
.card-sub,.hgx-card-sub{ font-size:12px !important; line-height:1.6 !important; color:var(--muted-fg) !important; }
/* 卡片标题与内容之间加一条统一 hairline，替代各页不同的视觉切分 */
.card-head,.hgx-card-head{
  display:flex !important; align-items:baseline !important; justify-content:space-between !important;
  gap:12px !important; padding-bottom:12px !important;
  border-bottom:1px solid var(--border-soft) !important; margin-bottom:14px !important;
}
/* 卡片堆叠间距统一 */
.stack>*+*,.side-stack>*+*{ margin-top:16px !important; }
.card+.card{ margin-top:16px; }

/* ---------- 46.6 表格收口 ---------- */
table{ border-collapse:separate !important; border-spacing:0 !important; width:100% !important; }
table th{
  font-size:12px !important; font-weight:600 !important; color:var(--muted-fg) !important;
  letter-spacing:.02em !important; text-align:left !important;
  padding:10px 12px !important; background:var(--subtle) !important;
  border-bottom:1px solid var(--border) !important; white-space:nowrap;
}
table td{
  font-size:13px !important; color:var(--fg-secondary) !important;
  padding:11px 12px !important; border-bottom:1px solid var(--border-soft) !important;
  vertical-align:middle !important;
}
table tbody tr:last-child td{ border-bottom:0 !important; }
table tbody tr{ transition:background .14s var(--ease); }
table tbody tr:hover td{ background:var(--hover) !important; }
.tablewrap,.lp-tablewrap{ border:1px solid var(--border) !important; border-radius:var(--block-r) !important; overflow:hidden !important; }
.tablewrap table th:first-child,.lp-tablewrap table th:first-child{ border-top-left-radius:var(--block-r); }

/* ---------- 46.7 胶囊 / 标签 / 开关 / 分段 ---------- */
.chip,.hgx-chip,.pill,.hg-pill,.badge,.tag,.hg-tag{
  border-radius:999px !important;
  font-weight:500 !important;
  letter-spacing:0 !important;
  transition:background .15s var(--ease),border-color .15s var(--ease),color .15s var(--ease) !important;
}
.chip,.hgx-chip{ height:var(--ctl-h-sm) !important; padding:0 11px !important; font-size:12px !important;
  display:inline-flex !important; align-items:center !important; gap:6px !important;
  background:var(--subtle) !important; border:1px solid var(--border) !important; color:var(--fg-secondary) !important; }
.chip:hover,.hgx-chip:hover{ border-color:var(--brand-border) !important; color:var(--fg) !important; background:var(--hover) !important; }
.chip.on,.hgx-chip.on{
  background:var(--brand-soft) !important; border-color:var(--brand-border) !important;
  color:var(--brand) !important; font-weight:600 !important;
}
.pill,.hg-pill,.badge,.tag,.hg-tag{ height:22px !important; padding:0 9px !important; font-size:11px !important;
  display:inline-flex !important; align-items:center !important; border:1px solid transparent !important; }
.pill.on,.hg-pill.on,.tag.on,.hg-tag.on{ background:var(--ok-soft) !important; color:var(--ok) !important; border-color:var(--ok-border) !important; }
.pill.off,.hg-pill.off,.tag.off,.hg-tag.off{ background:var(--err-soft) !important; color:var(--err) !important; border-color:var(--err-border) !important; }
/* 分段控件统一 */
.seg,.hgx-seg{ display:inline-flex !important; border:1px solid var(--border) !important;
  border-radius:var(--ctl-r) !important; overflow:hidden !important; background:var(--subtle) !important; }
.seg button,.hgx-seg button{
  height:32px !important; min-width:56px !important; padding:0 12px !important;
  border:0 !important; border-left:1px solid var(--border) !important;
  background:transparent !important; color:var(--muted-fg) !important;
  font-size:12px !important; font-weight:500 !important; border-radius:0 !important; cursor:pointer !important;
}
.seg button:first-child,.hgx-seg button:first-child{ border-left:0 !important; }
.seg button.active,.hgx-seg button.on{
  background:var(--brand-soft) !important; color:var(--brand) !important; font-weight:600 !important;
}
.seg button:hover,.hgx-seg button:hover{ background:var(--hover) !important; color:var(--fg) !important; }
/* 复选框 / 开关统一品牌红 */
input[type=checkbox],input[type=radio]{ accent-color:var(--brand) !important; }
.switch-row input[type=checkbox]:checked{ background:var(--brand-grad) !important; border-color:transparent !important; }
.switch-row{padding:12px 0 !important;}
.switch-row>span{font-size:13px !important;}
.switch-row .sub{font-size:12px !important; line-height:1.6 !important;}

/* ---------- 46.8 页面头统一 ---------- */
.page-title,.lp-title,.ov-title,.hgx-title{
  font-size:25px !important; line-height:1.22 !important; font-weight:700 !important;
  letter-spacing:-.025em !important; color:var(--fg) !important;
}
.page-desc,.lp-sub,.ov-desc,.hgx-desc{
  font-size:13px !important; line-height:1.6 !important; color:var(--muted-fg) !important;
}
.eyebrow,.lp-eyebrow,.ov-eyebrow{ font-size:11px !important; letter-spacing:.14em !important;
  color:var(--muted-fg) !important; font-weight:600 !important; text-transform:uppercase; }
/* 页头与内容的分隔统一 */
.page-head,.lp-head,.ov-head,.hgx-head{
  padding-bottom:16px !important; margin-bottom:20px !important;
  border-bottom:1px solid var(--border) !important;
}
.main .content{ padding:20px 24px 28px !important; }

/* ---------- 46.9 滚动条统一 ---------- */
.main ::-webkit-scrollbar{ width:10px; height:10px; }
.main ::-webkit-scrollbar-track{ background:transparent; }
.main ::-webkit-scrollbar-thumb{ background:var(--border-strong); border-radius:999px; border:3px solid transparent;
  background-clip:content-box; }
.main ::-webkit-scrollbar-thumb:hover{ background:var(--faint); background-clip:content-box; }

/* ============================================================
   46.10 红果页接入统一令牌（保留其深色品牌调性，只对齐秩序）
   ============================================================ */
#page-hongguo .hgx-card{ padding:20px !important; border-radius:var(--card-r) !important; }
#page-hongguo .hgx-grid{ gap:16px !important; }
#page-hongguo .hgx-col{ gap:16px !important; }
#page-hongguo .hgx-card-title{ font-size:14px !important; }
#page-hongguo .hgx-card-sub{ font-size:11px !important; color:var(--muted-fg) !important; }
#page-hongguo .hgx-d{ font-size:11px !important; line-height:1.6 !important; color:var(--muted-fg) !important; margin-top:6px !important; }
#page-hongguo .hgx-row-d{ font-size:11px !important; line-height:1.55 !important; color:var(--muted-fg) !important; }
#page-hongguo .hgx-k{ font-size:11px !important; color:var(--muted-fg) !important; letter-spacing:.02em; }
#page-hongguo .hgx-num span{ font-size:11px !important; color:var(--muted-fg) !important; }
#page-hongguo .hgx-sw-label{ font-size:11px !important; color:var(--fg-secondary) !important; }
#page-hongguo .hgx-field{ margin-top:18px !important; }
#page-hongguo .hgx-field:has(#hgSources){ margin-top:16px !important; }
#page-hongguo .hgx-chips{ flex-wrap:wrap !important; gap:8px !important; overflow-x:auto !important; }
#page-hongguo .hgx-grid>*,#page-hongguo .hgx-col{ min-width:0 !important; box-sizing:border-box !important; }
#page-hongguo .hgx-card{ box-sizing:border-box !important; max-width:100% !important; }
#page-hongguo .hgx-row{ flex-wrap:wrap !important; min-width:0 !important; }
#page-hongguo .hgx-cell{ border-radius:var(--block-r) !important; }
#page-hongguo .hgx-poster{ border-radius:var(--block-r) !important; }
/* hero 由橙棕渐变换为品牌红渐变，和全站主色同源 */
#page-hongguo .hgx-hero{
  border-radius:var(--card-r) !important;
  border:1px solid rgba(128,128,128,.22) !important;
  background:#141414 !important;
}
#page-hongguo .hgx-hero-mark{ background:var(--brand-grad) !important; }
#page-hongguo .hgx-badge{ border-radius:999px !important; }
#page-hongguo .hgx-primary{ border-radius:var(--ctl-r) !important; }

/* ============================================================
   46.14 红果页改版（效果图落地：页头 + 概览卡 + 四分区）
   全部限定 #page-hongguo，复用全局令牌，不引入新视觉体系
   ============================================================ */
#page-hongguo .hgx-eyebrow{ font-size:11px !important; letter-spacing:.14em !important;
  color:var(--muted-fg) !important; font-weight:600 !important; text-transform:uppercase;
  margin-bottom:7px !important; }
#page-hongguo .hgx-head{ height:auto !important; display:flex !important; align-items:flex-start !important;
  justify-content:space-between !important; gap:16px !important; }
#page-hongguo .hgx-head-l{ min-width:0 !important; flex:1 1 auto !important; }
#page-hongguo .hgx-head-r{ height:auto !important; flex:0 0 auto !important; align-items:center !important;
  justify-content:flex-end !important; gap:14px !important; }
/* 概览卡：改回浅色品牌底，保证亮/暗主题下文字对比度 */
#page-hongguo .hgx-hero{ border:1px solid var(--brand-border) !important;
  background:#141414 !important;
  padding:16px 18px !important; gap:14px !important; }
#page-hongguo .hgx-hero-title{ color:var(--fg) !important; }
#page-hongguo .hgx-hero-sub{ color:var(--fg-secondary) !important; white-space:normal !important; }
#page-hongguo .hgx-badge.n{ background:var(--subtle) !important; color:var(--muted-fg) !important;
  border:1px solid var(--border) !important; }
/* 概览六项指标 */
#page-hongguo .hgx-kv6{ display:grid !important; grid-template-columns:repeat(3,minmax(0,1fr)) !important;
  gap:14px !important; margin-top:14px !important; }
#page-hongguo .hgx-kv6 .hgx-cell{ min-height:78px !important; }
#page-hongguo .hgx-kv6 .hgx-v{ white-space:normal !important; word-break:break-all !important;
  display:-webkit-box !important; -webkit-line-clamp:2 !important; -webkit-box-orient:vertical !important;
  overflow:hidden !important; line-height:1.5 !important; }
/* 分区标题栏 */
#page-hongguo .hgx-secbar{ display:flex !important; align-items:flex-end !important; justify-content:space-between !important;
  gap:16px !important; margin:26px 0 12px !important; }
#page-hongguo .hgx-sectitle{ font-size:14px !important; font-weight:700 !important; color:var(--fg) !important;
  letter-spacing:-.01em !important; }
#page-hongguo .hgx-secsub{ margin-top:4px !important; font-size:11px !important; color:var(--muted-fg) !important; }
#page-hongguo .hgx-secbar-r{ display:flex !important; align-items:center !important; gap:10px !important; flex:0 0 auto !important; }
#page-hongguo .hgx-secbar-r .hgx-primary{ width:auto !important; margin-top:0 !important;
  padding:0 16px !important; height:var(--ctl-h) !important; }
#page-hongguo .hgx-secbar-r .hgx-btn{ height:var(--ctl-h) !important; }
#page-hongguo .hgx-secbar-r .hgx-btn:disabled,
#page-hongguo .hgx-secbar-r .hgx-primary:disabled{ opacity:.6 !important; cursor:default !important; }
/* 三列配置分区 */
#page-hongguo .hgx-grid3{ display:grid !important; grid-template-columns:repeat(3,minmax(0,1fr)) !important;
  gap:16px !important; margin-top:0 !important; align-items:stretch !important; }
#page-hongguo .hgx-grid3>.hgx-card{ display:flex !important; flex-direction:column !important;
  padding:18px !important; min-width:0 !important; }
#page-hongguo .hgx-grid3 .hgx-card-head{ margin-bottom:0 !important; align-items:flex-start !important; }
#page-hongguo .hgx-grid3 .hgx-card-sub{ margin-top:2px !important; }
#page-hongguo .hgx-field-row{ display:flex !important; align-items:center !important;
  justify-content:space-between !important; gap:10px !important; margin-top:7px !important; }
#page-hongguo .hgx-field-row .hgx-d{ margin-top:0 !important; }
#page-hongguo .hgx-chiptools{ display:flex !important; align-items:center !important; gap:6px !important; flex:0 0 auto !important; }
#page-hongguo .hgx-mini{ box-sizing:border-box !important; height:22px !important; min-height:22px !important;
  padding:0 9px !important; border:1px solid var(--border-strong) !important; border-radius:6px !important;
  background:var(--panel) !important; color:var(--fg-secondary) !important; font-size:11px !important;
  line-height:1 !important; cursor:pointer !important; font-family:inherit !important; }
#page-hongguo .hgx-mini:hover{ border-color:var(--brand-border) !important; color:var(--brand) !important; }
#page-hongguo .hgx-grid3 .hgx-chips{ flex-wrap:wrap !important; gap:8px !important; overflow:visible !important; }
#page-hongguo .hgx-grid3 .hgx-seg{ display:flex !important; width:100% !important; margin-top:7px !important; }
#page-hongguo .hgx-grid3 .hgx-seg button{ flex:1 1 0 !important; width:auto !important; }
#page-hongguo .hgx-grid3 .hgx-num{ max-width:none !important; width:100% !important; }
#page-hongguo .hgx-grid3 .hgx-num input{ width:100% !important; }
#page-hongguo .hgx-grid3 .hgx-warn{ margin-top:auto !important; }

/* 同一行并排的数字框（转码高度/码率/缓存）：不继承卡片内单列输入框的 100% 宽度 */
#page-hongguo .hgx-grid3 .hgx-numrow{ justify-content:flex-start !important; flex-wrap:wrap !important; gap:8px 10px !important; }
#page-hongguo .hgx-grid3 .hgx-numrow .hgx-num{ width:auto !important; flex:0 0 auto !important; max-width:none !important; }
#page-hongguo .hgx-grid3 .hgx-numrow .hgx-num input{ width:70px !important; min-width:0 !important; }
#page-hongguo .hgx-grid3 .hgx-numrow .hgx-num input::-webkit-outer-spin-button,
#page-hongguo .hgx-grid3 .hgx-numrow .hgx-num input::-webkit-inner-spin-button{ -webkit-appearance:none !important; margin:0 !important; }
#page-hongguo .hgx-grid3 .hgx-numrow .hgx-num span{ white-space:nowrap !important; }
#page-hongguo .hgx-chkrow{ display:flex; flex-wrap:wrap; gap:8px !important; margin-top:8px !important; }
#page-hongguo .hgx-chk{ display:inline-flex; align-items:center; gap:7px; font-size:13px;
  padding:5px 12px; border:1px solid var(--border,#ddd); border-radius:999px;
  background:var(--subtle,#f6f6f6); color:var(--fg-secondary,#555); cursor:pointer;
  user-select:none; transition:border-color .14s,background .14s,color .14s; }
#page-hongguo .hgx-chk:hover{ border-color:var(--accent,#3a7); color:var(--fg,#111); }
#page-hongguo .hgx-chk input[type=checkbox]{ width:14px !important; height:14px !important;
  min-width:14px !important; min-height:14px !important; margin:0 !important; flex:none;
  accent-color:var(--accent,#3a7); cursor:pointer; }
#page-hongguo .hgx-chk:has(input:checked){ border-color:var(--accent,#3a7);
  background:color-mix(in srgb,var(--accent,#3a7) 12%,transparent); color:var(--fg,#111); font-weight:600; }
#page-hongguo .hgx-chk:has(input:focus-visible){ box-shadow:0 0 0 3px var(--ring,rgba(58,167,119,.25)); }
/* 内核更新分区：只留「当前版本」一格，横向自适应，不再撑四列 */
#page-hongguo .hgx-upd-top{ display:flex !important; flex-wrap:wrap !important; gap:14px !important; }
#page-hongguo .hgx-upd-top .hgx-cell{ min-height:64px !important; flex:0 1 auto !important; min-width:200px !important; }
#page-hongguo .hgx-upd-line{ margin-top:14px !important; display:flex !important; align-items:center !important;
  gap:8px !important; flex-wrap:wrap !important; }
#page-hongguo .hgx-upd-prog{ margin-top:14px !important; }
#page-hongguo .hgx-upd-bar{ height:6px !important; border-radius:999px !important;
  background:var(--border-strong) !important; overflow:hidden !important; }
#page-hongguo .hgx-upd-bar i{ display:block !important; height:100% !important; width:0; border-radius:999px !important;
  background:var(--brand-grad) !important; transition:width .3s ease !important; }
#page-hongguo .hgx-upd-txt{ margin-top:7px !important; font-size:11px !important; color:var(--fg-secondary) !important; }
#page-hongguo .hgx-upd-smoke{ margin-top:14px !important; display:flex !important; align-items:center !important;
  gap:8px !important; flex-wrap:wrap !important; }
#page-hongguo .hgx-upd-log{ margin-top:14px !important; border-top:1px solid var(--border) !important;
  padding-top:12px !important; }
#page-hongguo .hgx-upd-log summary{ font-size:12px !important; color:var(--fg-secondary) !important;
  cursor:pointer !important; list-style:none !important; }
#page-hongguo .hgx-upd-log summary::-webkit-details-marker{ display:none !important; }
#page-hongguo .hgx-upd-log summary::before{ content:"▸ "; color:var(--brand) !important; }
#page-hongguo .hgx-upd-log[open] summary::before{ content:"▾ "; }
#page-hongguo .hgx-upd-log pre{ margin:10px 0 0 !important; font-size:11px !important; line-height:1.7 !important;
  color:var(--muted-fg) !important; white-space:pre-wrap !important; word-break:break-word !important;
  max-height:200px !important; overflow:auto !important; font-family:inherit !important; }
@media (max-width:1500px){
  #page-hongguo .hgx-grid3{ grid-template-columns:repeat(2,minmax(0,1fr)) !important; }
  #page-hongguo .hgx-kv6{ grid-template-columns:repeat(3,minmax(0,1fr)) !important; }
}
@media (max-width:1000px){
  #page-hongguo .hgx-grid3{ grid-template-columns:minmax(0,1fr) !important; }
  #page-hongguo .hgx-upd-top{ grid-template-columns:repeat(2,minmax(0,1fr)) !important; }
}



/* ============================================================
   46.11 媒体库页接入统一令牌
   ============================================================ */
#page-library .lp-btn{ height:var(--ctl-h) !important; font-size:13px !important; }
#page-library .lp-card{ border-radius:var(--card-r) !important; padding:20px !important; }
#page-library .lp-tab{ height:30px !important; font-size:12px !important; }
#page-library .lp-table th{ font-size:12px !important; }
#page-library .lp-table td{ font-size:13px !important; }

/* ============================================================
   46.12 概览页接入统一令牌
   ============================================================ */
#page-overview .ov-card{ border-radius:var(--card-r) !important; padding:18px !important; }
#page-overview .ov-card:hover{ transform:none !important; box-shadow:var(--shadow-sm) !important; }



/* ---------- 46.13 组件尺寸二次收口 ---------- */
/* 通用按钮：统一 34px，border-box 保证实测值与声明一致 */
button:where(:not(.nav-item):not(.lp-link):not(.hgx-link):not(.hgx-chip):not(.on)),
.btn,.ov-btn,.lp-btn,.hgx-btn,.hgx-primary{
  box-sizing:border-box !important;
  height:var(--ctl-h) !important;
  min-height:var(--ctl-h) !important;
  line-height:1 !important;
  padding:0 14px !important;
  font-size:13px !important;
  border-radius:var(--ctl-r) !important;
}
/* 小按钮：统一 28px */
button.small,.btn.small,.ov-btn.small,.lp-btn.small{
  box-sizing:border-box !important;
  height:var(--ctl-h-sm) !important;
  min-height:var(--ctl-h-sm) !important;
  padding:0 10px !important;
  font-size:12px !important;
  border-radius:var(--ctl-r) !important;
}
/* 侧栏导航：独立高度档 38px */
.nav-item{
  box-sizing:border-box !important;
  height:38px !important;
  min-height:38px !important;
  line-height:1 !important;
  border-radius:var(--ctl-r) !important;
}
/* 圆形/方图标按钮 */
.theme-toggle{
  box-sizing:border-box !important;
  width:34px !important; height:34px !important;
  padding:0 !important; border-radius:var(--ctl-r) !important;
}
/* chip / 标签按钮统一 26px 胶囊 */
.chip,.hgx-chip,button.on{
  box-sizing:border-box !important;
  height:var(--ctl-h-sm) !important;
  min-height:var(--ctl-h-sm) !important;
  padding:0 10px !important;
  font-size:12px !important;
  line-height:1 !important;
  border-radius:999px !important;
}
/* 复选框最小尺寸统一（开关形控件保持原尺寸） */
input[type=checkbox]{ min-width:16px !important; min-height:16px !important; }

/* ---------- 46.14 层级与对齐收口 ---------- */
/* 概览大数字：30px -> 24px，与全站标题层级匹配 */
.stat .n{
  font-size:24px !important;
  line-height:1.15 !important;
  font-weight:600 !important;
  letter-spacing:-.02em !important;
  font-variant-numeric:tabular-nums !important;
}
/* 卡片标题统一 14px（原概览 20px / 其他页 14px） */
.ov-card-title,.card-title,.hgx-card-title{
  font-size:14px !important;
  line-height:1.35 !important;
  font-weight:600 !important;
  letter-spacing:-.01em !important;
}
/* 表格：表头/单元格字号与垂直对齐统一 */
table th,.lp-table th{ font-size:12px !important; font-weight:500 !important; vertical-align:middle !important; }
table td,.lp-table td{ font-size:13px !important; vertical-align:middle !important; }
table th,table td{ vertical-align:middle !important; }
/* 红果页：芯片、按钮与全站同档 */
#page-hongguo .hgx-chips .hgx-chip,
#page-hongguo .hgx-chip{
  box-sizing:border-box !important;
  height:var(--ctl-h-sm) !important; min-height:var(--ctl-h-sm) !important;
  padding:0 10px !important; font-size:12px !important;
  line-height:1 !important; border-radius:999px !important;
}
#page-hongguo .hgx-btn{
  box-sizing:border-box !important;
  height:var(--ctl-h) !important; padding:0 14px !important; font-size:13px !important;
}
#page-hongguo button:where(:not(.nav-item):not(.hgx-link):not(.hgx-chip):not(.theme-toggle):not(.hgx-primary):not(.hgx-btn)){
  box-sizing:border-box !important;
  height:var(--ctl-h-sm) !important;
  padding:0 10px !important; font-size:12px !important;
  border-radius:var(--ctl-r) !important;
}
/* 页头：长内容允许换行，避免右侧日期/按钮溢出 */
.ov-head,.lp-head,.hgx-head{ flex-wrap:wrap !important; }
.ov-head>*,.lp-head>*,.hgx-head>*{ min-width:0 !important; }

/* 红果页主按钮/次按钮回到 34px 档 */
#page-hongguo .hgx-primary{ height:var(--ctl-h) !important; padding:0 16px !important; font-size:13px !important; }
#page-hongguo .hgx-btn{ height:var(--ctl-h) !important; padding:0 14px !important; font-size:13px !important; }
/* 侧栏与顶栏长文本防截断：允许省略号而不是硬切 */
.nav-item span,.nav-item .nav-label{ overflow:hidden !important; text-overflow:ellipsis !important; white-space:nowrap !important; }

/* 红果页：长状态文案允许换行，不再被裁切 */
#page-hongguo #hgHint,
#page-hongguo #hgStLatency{
  white-space:normal !important;
  overflow:visible !important;
  text-overflow:clip !important;
  line-height:1.6 !important;
  display:block !important;
}

/* ============================================================
   47. 深色科技主题 · 终局覆盖层
   深海军蓝底 + 青蓝电光主色 + 玻璃拟态面板 + 细网格背景。
   默认深色；浅色主题保留可切换。
   ============================================================ */
html[data-theme="dark"]{
  --bg:#0b0b0b !important;
  --panel:#0f0f0f !important;
  --sidebar:#0a0a0a !important;
  --raised:#111111 !important;
  --subtle:#0f0f0f !important;
  --hover:#131313 !important;
  --fg:#eeeeee !important;
  --fg-secondary:#c9c9c9 !important;
  --muted-fg:#9a9a9a !important;
  --faint:#6d6d6d !important;
  --border:rgba(159,159,159,.14) !important;
  --border-strong:rgba(159,159,159,.28) !important;
  --border-soft:rgba(159,159,159,.075) !important;
  --brand:#9f9f9f !important;
  --brand-2:#b2b2b2 !important;
  --brand-soft:rgba(159,159,159,.12) !important;
  --brand-border:rgba(159,159,159,.30) !important;
  --brand-grad:#141414 !important;
  --accent:var(--brand) !important;
  --accent-soft:var(--brand-soft) !important;
  --accent-border:var(--brand-border) !important;
  --focus:rgba(159,159,159,.44) !important;
  --ring:rgba(159,159,159,.18) !important;
  --primary:#9f9f9f !important;
  --primary-fg:#0e0e0e !important;
  --primary-hover:#979797 !important;
  --ok:#bdbdbd !important;
  --ok-soft:rgba(189,189,189,.12) !important;
  --ok-border:rgba(189,189,189,.28) !important;
  --warn:#c7c7c7 !important;
  --warn-soft:rgba(199,199,199,.12) !important;
  --warn-border:rgba(199,199,199,.28) !important;
  --err:#989898 !important;
  --err-soft:rgba(152,152,152,.12) !important;
  --err-border:rgba(152,152,152,.28) !important;
  --hg:#8c8c8c !important;
  --hg-soft:rgba(140,140,140,.14) !important;
  --hg-border:rgba(140,140,140,.32) !important;
  --code-bg:#080808 !important;
  --code-fg:#d6d6d6 !important;
  --shadow-xs:0 1px 2px rgba(0,0,0,.55) !important;
  --shadow-sm:0 2px 8px rgba(0,0,0,.5) !important;
  --shadow-md:0 18px 40px -26px rgba(0,0,0,.9) !important;
  --shadow-lg:0 30px 70px -32px rgba(0,0,0,.95) !important;
}

/* 背景：深空蓝 + 两处光晕 + 极淡网格 */
[data-theme="dark"] html,[data-theme="dark"] body{background:#0b0b0b !important}
[data-theme="dark"] body{
  background:
    #141414,
    #0b0b0b !important;
  background-attachment:fixed !important;
}
[data-theme="dark"] body::before{
  content:"";position:fixed;inset:0;z-index:0;pointer-events:none;
  background-image:
    #141414;
  background-size:46px 46px;
  -webkit-mask-image:#141414;
  mask-image:#141414;
}
[data-theme="dark"] .layout{position:relative;z-index:1}

/* 侧栏 / 顶栏：玻璃 */
[data-theme="dark"] .sidebar{
  background:#141414 !important;
  border-right:1px solid var(--border-soft) !important;
  backdrop-filter:blur(18px) saturate(140%);
}
[data-theme="dark"] .brand-mark{
  background:#141414 !important;
  border:1px solid rgba(159,159,159,.34) !important;
  color:#e0e0e0 !important;
  box-shadow:0 0 22px -6px rgba(159,159,159,.55),inset 0 1px 0 rgba(255,255,255,.10) !important;
}
[data-theme="dark"] .brand-name{color:#f7f7f7 !important}
[data-theme="dark"] .brand-sub{color:var(--muted-fg) !important}
[data-theme="dark"] .topbar{
  background:rgba(10,10,10,.72) !important;
  border-bottom:1px solid var(--border-soft) !important;
  backdrop-filter:blur(18px) saturate(150%) !important;
}
[data-theme="dark"] .nav-item.active{
  background:#141414 !important;
  color:#dddddd !important;
}
[data-theme="dark"] .nav-item.active::before{
  width:3px !important;background:#141414 !important;
  box-shadow:0 0 14px rgba(159,159,159,.75) !important;
}
[data-theme="dark"] .local-label,[data-theme="dark"] .theme-toggle{
  background:rgba(19,19,19,.72) !important;border-color:var(--border) !important;
}
[data-theme="dark"] .theme-toggle:hover{border-color:var(--brand-border) !important;color:#dddddd !important}

/* 面板：玻璃渐变 + 顶部内高光 */
[data-theme="dark"] .card,
[data-theme="dark"] .page-hero,
[data-theme="dark"] .stat,
[data-theme="dark"] .lib,
[data-theme="dark"] .cache-item{
  background:#141414 !important;
  border:1px solid var(--border) !important;
  box-shadow:inset 0 1px 0 rgba(255,255,255,.045),0 22px 44px -32px rgba(0,0,0,.95) !important;
}
[data-theme="dark"] .card:hover,
[data-theme="dark"] .lib:hover,
[data-theme="dark"] .cache-item:hover,
[data-theme="dark"] .stat:hover{
  border-color:rgba(159,159,159,.34) !important;
  box-shadow:inset 0 1px 0 rgba(255,255,255,.06),0 0 0 1px rgba(159,159,159,.10),0 24px 48px -30px rgba(0,0,0,1) !important;
}
[data-theme="dark"] .card.capability::after{background:#141414 !important}

/* 标题与统计数字 */
[data-theme="dark"] h2.page-title,[data-theme="dark"] .ov-title{
  color:#f8f8f8 !important;text-shadow:0 0 28px rgba(159,159,159,.16) !important;
}
[data-theme="dark"] .eyebrow,[data-theme="dark"] .ov-eyebrow{color:#b2b2b2 !important;letter-spacing:.14em !important}
[data-theme="dark"] .stat .n{
  background:#141414 !important;
  -webkit-background-clip:text !important;background-clip:text !important;
  color:transparent !important;-webkit-text-fill-color:transparent !important;
}
[data-theme="dark"] .stat-label{color:var(--fg-secondary) !important;letter-spacing:.04em !important}

/* 按钮：电光渐变主按钮 + 暗玻璃次按钮 */
[data-theme="dark"] .btn.primary,
[data-theme="dark"] button.primary,
[data-theme="dark"] .hgx-primary,
[data-theme="dark"] .lp-btn-dark{
  background:var(--brand-grad) !important;
  color:#ffffff !important;
  border-color:transparent !important;
  box-shadow:0 10px 26px -14px rgba(159,159,159,.75),inset 0 1px 0 rgba(255,255,255,.40) !important;
}
[data-theme="dark"] .btn.primary:hover,
[data-theme="dark"] button.primary:hover,
[data-theme="dark"] .hgx-primary:hover,
[data-theme="dark"] .lp-btn-dark:hover{
  filter:brightness(1.06) !important;
  box-shadow:0 12px 30px -12px rgba(159,159,159,.85),inset 0 1px 0 rgba(255,255,255,.45) !important;
}
[data-theme="dark"] .btn:not(.primary),
[data-theme="dark"] .hgx-btn,
[data-theme="dark"] .lp-btn{
  background:rgba(19,19,19,.78) !important;
  border-color:var(--border) !important;
  color:var(--fg-secondary) !important;
}
[data-theme="dark"] .btn:not(.primary):hover,
[data-theme="dark"] .hgx-btn:hover,
[data-theme="dark"] .lp-btn:hover{
  background:rgba(27,27,27,.92) !important;
  border-color:var(--brand-border) !important;
  color:#f1f1f1 !important;
}

/* 输入控件 */
[data-theme="dark"] input:not([type=checkbox]):not([type=radio]),
[data-theme="dark"] textarea,[data-theme="dark"] select{
  background:rgba(14,14,14,.92) !important;
  border-color:rgba(159,159,159,.22) !important;
  color:var(--fg) !important;
}
[data-theme="dark"] input:not([type=checkbox]):not([type=radio]):hover,
[data-theme="dark"] textarea:hover,[data-theme="dark"] select:hover{
  border-color:rgba(159,159,159,.34) !important;
}
[data-theme="dark"] input:not([type=checkbox]):not([type=radio]):focus,
[data-theme="dark"] textarea:focus,[data-theme="dark"] select:focus{
  border-color:rgba(159,159,159,.72) !important;
  box-shadow:0 0 0 3px rgba(159,159,159,.16) !important;
}
[data-theme="dark"] ::placeholder{color:#6e6e6e !important}

/* 开关 */
[data-theme="dark"] .switch-row input[type=checkbox]{
  background:rgba(159,159,159,.10) !important;
  border-color:rgba(159,159,159,.28) !important;
}
[data-theme="dark"] .switch-row input[type=checkbox]:checked{
  background:var(--brand-grad) !important;
  border-color:transparent !important;
  box-shadow:0 0 16px -6px rgba(159,159,159,.75) !important;
}

/* 表格 / 分隔 / 滚动条 */
[data-theme="dark"] thead th{color:#919191 !important;border-bottom-color:var(--border) !important}
[data-theme="dark"] tbody tr:hover{background:rgba(159,159,159,.05) !important}
[data-theme="dark"] *::-webkit-scrollbar-thumb{background:rgba(159,159,159,.22) !important;background-clip:content-box !important}
[data-theme="dark"] *::-webkit-scrollbar-thumb:hover{background:rgba(159,159,159,.32) !important;background-clip:content-box !important}
[data-theme="dark"] ::selection{background:rgba(159,159,159,.24) !important;color:#f8f8f8 !important}

/* 移动端底部导航 */
[data-theme="dark"] .bottom-nav{
  background:rgba(10,10,10,.86) !important;
  border-top:1px solid var(--border-soft) !important;
  backdrop-filter:blur(20px) saturate(150%) !important;
}

/* 概览页：并入同一套深空蓝 */
[data-theme="dark"] #page-overview{
  --ov-bg:transparent !important;
  --ov-card:#0f0f0f !important;
  --ov-card-hi:#111111 !important;
  --ov-line:rgba(159,159,159,.14) !important;
  --ov-sep:rgba(159,159,159,.10) !important;
  --ov-fg:#f1f1f1 !important;
  --ov-fg2:#a4a4a4 !important;
  --ov-fg3:#737373 !important;
  --ov-accent:#9f9f9f !important;
  --ov-ok:#bdbdbd !important;
  --ov-ico:rgba(159,159,159,.12) !important;
  --ov-ico-fg:#979797 !important;
  --ov-eyebrow:#b2b2b2 !important;
  --ov-ghost-bg:rgba(19,19,19,.78) !important;
  --ov-ghost-bd:rgba(159,159,159,.16) !important;
  --ov-ghost-fg:#d0d0d0 !important;
  --ov-badge-fg:#cecece !important;
  --ov-badge-bg:rgba(189,189,189,.12) !important;
  --ov-badge-bd:rgba(189,189,189,.28) !important;
  --ov-shadow:0 22px 44px -32px rgba(0,0,0,.95) !important;
  background:transparent !important;
}
[data-theme="dark"] #page-overview .ov-card{
  background:#141414 !important;
  border-color:var(--ov-line) !important;
  box-shadow:inset 0 1px 0 rgba(255,255,255,.045),var(--ov-shadow) !important;
}
[data-theme="dark"] #page-overview .ov-btn.primary{
  background:var(--brand-grad) !important;color:#ffffff !important;border-color:transparent !important;
  box-shadow:0 10px 26px -14px rgba(159,159,159,.75),inset 0 1px 0 rgba(255,255,255,.40) !important;
}
[data-theme="dark"] #page-overview .ov-cap{border-color:var(--ov-line) !important}
[data-theme="dark"] #page-overview .ov-cap-ico{box-shadow:0 0 16px -6px rgba(159,159,159,.55)}
[data-theme="dark"] #page-overview .ov-switch-row input:checked + .ov-switch{
  background:rgba(159,159,159,.22) !important;border-color:rgba(159,159,159,.55) !important;
}
[data-theme="dark"] #page-overview .ov-switch-row input:checked + .ov-switch::after{background:#9f9f9f !important}

/* ============================================================
   48. 概览驾驶舱（新版布局）
   ============================================================ */
body:has(.page.active#page-overview) .content{
  max-width:1480px !important;padding-left:24px !important;padding-right:24px !important;
}
#page-overview{padding:22px 0 44px !important;background:transparent !important}

.db-hero{position:relative;display:flex;justify-content:space-between;gap:32px;
  padding:30px 32px;border-radius:18px;overflow:hidden;
  border:1px solid rgba(159,159,159,.17);
  background:
    #141414;
  box-shadow:inset 0 1px 0 rgba(255,255,255,.05),0 30px 60px -40px #000000;
}
.db-hero::after{content:"";position:absolute;inset:0;pointer-events:none;
  background-image:#141414;
  background-size:38px 38px;
  -webkit-mask-image:#141414;
  mask-image:#141414;
}
.db-hero-l{position:relative;z-index:1;min-width:0}
.db-eyebrow{display:inline-flex;align-items:center;gap:8px;font-size:11px;font-weight:600;
  letter-spacing:.18em;color:#b2b2b2;text-transform:uppercase}
.db-pulse{width:6px;height:6px;border-radius:50%;background:#bdbdbd;
  box-shadow:0 0 0 4px rgba(189,189,189,.14),0 0 12px rgba(189,189,189,.9)}
.db-title{margin:12px 0 0;font-size:36px;line-height:1.12;font-weight:700;letter-spacing:-.03em;color:#f7f7f7}
.db-title-glow{margin-left:10px;background:#141414;
  -webkit-background-clip:text;background-clip:text;color:transparent;-webkit-text-fill-color:transparent;
  filter:drop-shadow(0 0 22px rgba(159,159,159,.28))}
.db-desc{margin:12px 0 0;font-size:14px;line-height:1.6;color:#a4a4a4;max-width:60ch}
.db-actions{display:flex;align-items:center;gap:10px;margin-top:22px;flex-wrap:wrap}
.db-actions .ov-updated{font-size:12px;color:#737373;margin-right:2px}

.db-hero-r{position:relative;z-index:1;display:flex;flex-direction:column;align-items:center;
  justify-content:center;gap:10px;flex:0 0 auto}
.db-orbit{position:relative;width:136px;height:136px;display:grid;place-items:center}
.db-orbit-ring{position:absolute;inset:0;border-radius:50%;border:1px dashed rgba(159,159,159,.38);
  animation:dbSpin 22s linear infinite}
.db-orbit-ring2{position:absolute;inset:13px;border-radius:50%;
  border:1px solid rgba(159,159,159,.16);
  box-shadow:inset 0 0 40px -10px rgba(159,159,159,.35),0 0 50px -16px rgba(159,159,159,.5)}
.db-orbit-core{display:flex;flex-direction:column;align-items:center;gap:3px;text-align:center}
.db-live-dot{width:8px;height:8px;border-radius:50%;background:#bdbdbd;
  box-shadow:0 0 0 5px rgba(189,189,189,.12),0 0 18px rgba(189,189,189,.85)}
.db-orbit-core b{font-size:17px;font-weight:600;color:#f8f8f8;letter-spacing:.02em}
.db-orbit-core small{font-size:9px;letter-spacing:.26em;color:#838383}
.db-orbit-note{font-size:11px;color:#919191;letter-spacing:.02em}
@keyframes dbSpin{to{transform:rotate(360deg)}}

.db-kpis{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:14px;margin-top:16px}
.db-kpi{position:relative;padding:16px 18px !important;border-radius:14px !important;overflow:hidden}
.db-kpi::after{content:"";position:absolute;right:-30px;top:-40px;width:120px;height:120px;border-radius:50%;
  background:#141414;pointer-events:none}
.db-kpi-top{display:flex;align-items:center;justify-content:space-between;gap:10px}
.db-spark{width:72px;height:24px;flex:none;opacity:.85}
.db-spark path{fill:none;stroke:#9f9f9f;stroke-width:1.6;stroke-linecap:round;
  vector-effect:non-scaling-stroke;filter:drop-shadow(0 0 6px rgba(159,159,159,.5))}
.db-kpi .n{margin-top:10px}
.db-kpi .stat-meta{margin-top:4px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}

.db-grid{display:grid;grid-template-columns:minmax(0,1.6fr) minmax(300px,.9fr);gap:16px;
  margin-top:16px;align-items:start}
.db-main,.db-side{display:flex;flex-direction:column;gap:16px;min-width:0}
.db-card{padding:20px 22px !important;border-radius:16px !important}
.db-card-head-l{display:flex;align-items:flex-start;gap:12px;min-width:0}
.db-card-ico{width:36px;height:36px;border-radius:11px;flex:none;display:grid;place-items:center;
  background:rgba(159,159,159,.10);border:1px solid rgba(159,159,159,.22);color:#979797;
  box-shadow:0 0 18px -8px rgba(159,159,159,.6)}
.db-card-ico svg{width:18px;height:18px;fill:none;stroke:currentColor;stroke-width:1.7;
  stroke-linecap:round;stroke-linejoin:round}
.db-card .ov-card-title{font-size:17px}
.db-card .ov-card-sub{margin-top:3px;font-size:12px}
#page-overview .ov-card-head.inline .ov-card-title{flex:none !important}
#page-overview .ov-card-head{align-items:flex-start}
.db-live-kv{margin-top:16px}
.db-live-kv .ov-row{padding:9px 0;border-bottom:1px dashed rgba(159,159,159,.09)}
.db-live-kv .ov-row:last-child{border-bottom:0}
#page-overview .ov-concl{margin-top:18px}
#page-overview .ov-sep{margin-top:18px}

.db-caps{display:flex;flex-direction:column;gap:10px;margin-top:16px}
.db-cap{display:flex;align-items:flex-start;gap:12px;padding:12px 13px;border-radius:12px;
  background:rgba(15,15,15,.55);border:1px solid rgba(159,159,159,.10);
  transition:border-color .18s,background .18s,transform .18s}
.db-cap:hover{border-color:rgba(159,159,159,.28);background:rgba(20,20,20,.8);transform:translateY(-1px)}
.db-cap-ico{width:32px;height:32px;border-radius:9px;flex:none;display:grid;place-items:center;
  background:rgba(159,159,159,.08);border:1px solid rgba(159,159,159,.16);color:#979797}
.db-cap-ico svg{width:16px;height:16px;fill:none;stroke:currentColor;stroke-width:1.7;
  stroke-linecap:round;stroke-linejoin:round}
.db-cap-t{font-size:13.5px;font-weight:600;color:#f1f1f1;line-height:1.35}
.db-cap-s{font-size:12px;color:#a0a0a0;line-height:1.55;margin-top:3px}

@media (max-width:1180px){
  .db-grid{grid-template-columns:minmax(0,1fr)}
  .db-side{order:2}
}
@media (max-width:860px){
  .db-hero{flex-direction:column;padding:24px}
  .db-hero-r{flex-direction:row;justify-content:flex-start;gap:18px}
  .db-orbit{width:104px;height:104px}
  .db-title{font-size:30px}
}
@media (max-width:720px){
  body:has(.page.active#page-overview) .content{padding-left:14px !important;padding-right:14px !important}
  #page-overview{padding-top:14px !important}
  .db-kpis{grid-template-columns:repeat(2,minmax(0,1fr))}
  .db-kpi .stat-meta{white-space:normal !important}
  .db-title{font-size:26px}
  .db-actions{gap:8px}
}

/* ============================================================
   49. 全站统一改版：页头 / 卡片 / 表格 / 表单 / 弹层
   ============================================================ */
.page-eyebrow{display:inline-flex;align-items:center;gap:9px;margin:2px 0 12px;
  font-size:11px;font-weight:600;letter-spacing:.18em;text-transform:uppercase;color:#b2b2b2}
.page-eyebrow::before{content:"";width:18px;height:1px;flex:none;
  background:#141414}

h2.page-title{font-size:29px !important;font-weight:700 !important;letter-spacing:-.03em !important;
  line-height:1.14 !important;color:#f7f7f7 !important;margin:0 0 9px !important;
  text-shadow:0 0 28px rgba(159,159,159,.14)}
.page-desc{font-size:13px !important;line-height:1.65 !important;color:#a0a0a0 !important;
  max-width:82ch;margin:0 0 22px !important}

/* 媒体库 / 红果页头与通用页头同刻度 */
.lp-head,.hgx-head{border-bottom:1px solid rgba(159,159,159,.10) !important;
  padding-bottom:18px !important;margin-bottom:20px !important}
.lp-eyebrow,.hgx-eyebrow{color:#b2b2b2 !important;letter-spacing:.18em !important;font-weight:600 !important}
.lp-title,.hgx-title{font-size:29px !important;font-weight:700 !important;letter-spacing:-.03em !important;
  line-height:1.14 !important;color:#f7f7f7 !important}
.lp-sub,.hgx-desc{font-size:13px !important;color:#a0a0a0 !important}

/* 卡片统一：玻璃面板 + 更大的圆角与内边距 */
.card{border-radius:16px !important;padding:22px !important}
.card-title{font-size:15px !important;font-weight:600 !important;letter-spacing:-.01em !important;
  color:#f1f1f1 !important;display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:6px}
.card-sub{font-size:12.5px !important;line-height:1.65 !important;color:#a0a0a0 !important}
.card-title + .card-sub{margin-top:0}
.card:hover{border-color:rgba(159,159,159,.28) !important}

/* 表格统一：紧凑表头 + 行 hover + 细分割 */
table{width:100%;border-collapse:separate;border-spacing:0}
thead th{font-size:11px !important;font-weight:600 !important;letter-spacing:.08em !important;
  text-transform:uppercase;color:#919191 !important;padding:10px 12px !important;
  border-bottom:1px solid rgba(159,159,159,.14) !important;background:rgba(15,15,15,.45)}
tbody td{padding:11px 12px !important;font-size:13px !important;
  border-bottom:1px solid rgba(159,159,159,.065) !important;color:#d2d2d2}
tbody tr:last-child td{border-bottom:0 !important}
tbody tr:hover{background:rgba(159,159,159,.045) !important}

/* 表单控件统一高度与圆角 */
input:not([type=checkbox]):not([type=radio]),select{height:36px !important;border-radius:10px !important}
textarea{border-radius:10px !important}
input[type=checkbox],input[type=radio]{accent-color:#9f9f9f}
label{color:#d2d2d2}

/* 徽标 / 胶囊 */
.badge,.ov-badge,.hgx-badge,.tag,.pill{border-radius:999px !important;font-weight:500}

/* 弹层 / 抽屉 */
.lv-box,.modal-box,.dlg{background:#141414 !important;
  border:1px solid rgba(159,159,159,.20) !important;border-radius:18px !important;
  box-shadow:0 40px 90px -40px #000000,inset 0 1px 0 rgba(255,255,255,.05) !important}
.lv-mask,.modal-mask{background:rgba(6,6,6,.72) !important;backdrop-filter:blur(6px)}

/* Toast */
#toast{background:rgba(15,15,15,.96) !important;border:1px solid rgba(159,159,159,.22) !important;
  border-radius:12px !important;box-shadow:0 24px 50px -24px #000000 !important}

/* 内容区呼吸 */
.content{padding-top:26px !important}
.page-head{margin-bottom:22px}

/* 设置项：字段网格 + 开关行 */
.field-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:14px;max-width:580px;margin:4px 0 8px}
.field-grid .field{max-width:none !important}
.field>span:first-child{display:block;font-size:12.5px;color:#aeaeae;margin-bottom:6px}
.switch-row{display:flex;align-items:flex-start;gap:12px;padding:13px 0 !important;margin:0 !important;
  border-bottom:1px solid rgba(159,159,159,.075)}
.switch-row:last-of-type{border-bottom:0}
.switch-row>span{font-size:13.5px;color:#ebebeb;line-height:1.45}
.switch-row .sub{display:block;margin-top:3px;font-size:12px;color:#929292;line-height:1.55}
.card-title label{float:none !important;margin-left:auto;background:rgba(159,159,159,.07);
  border:1px solid rgba(159,159,159,.20);padding:5px 11px;border-radius:999px;color:#cfcfcf}
.btn-row{margin-top:16px !important;display:flex;gap:10px;flex-wrap:wrap}

@media (max-width:720px){
  h2.page-title,.lp-title,.hgx-title{font-size:24px !important}
  .page-desc{font-size:12.5px !important}
  .card{padding:18px !important;border-radius:14px !important}
  thead th{padding:9px 10px !important}
  tbody td{padding:10px !important}
}

/* ============================================================
   50. 控制台精修：去掉装饰噪音，回到仪表盘本身
   —— 中性石墨底、单一青色只服务交互、语义色只表达状态。
   ============================================================ */
html[data-theme="dark"]{
  --bg:#0b0b0b !important;
  --panel:#0f0f0f !important;
  --sidebar:#0b0b0b !important;
  --raised:#161616 !important;
  --subtle:#0d0d0d !important;
  --hover:#181818 !important;
  --fg:#f1f1f1 !important;
  --fg-secondary:#c7c7c7 !important;
  --muted-fg:#949494 !important;
  --faint:#656565 !important;
  --border:rgba(255,255,255,.085) !important;
  --border-strong:rgba(255,255,255,.18) !important;
  --border-soft:rgba(255,255,255,.055) !important;
  --brand:#9f9f9f !important;
  --brand-2:#b2b2b2 !important;
  --brand-soft:rgba(159,159,159,.10) !important;
  --brand-border:rgba(159,159,159,.30) !important;
  --brand-grad:#141414 !important;
  --accent:var(--brand) !important;
  --accent-soft:var(--brand-soft) !important;
  --accent-border:var(--brand-border) !important;
  --focus:rgba(159,159,159,.40) !important;
  --ring:rgba(159,159,159,.14) !important;
  --primary:#9f9f9f !important;
  --primary-fg:#ffffff !important;
  --primary-hover:#b2b2b2 !important;
  --ok:#aeaeae !important;
  --ok-soft:rgba(174,174,174,.10) !important;
  --ok-border:rgba(174,174,174,.26) !important;
  --warn:#b8b8b8 !important;
  --warn-soft:rgba(184,184,184,.10) !important;
  --warn-border:rgba(184,184,184,.26) !important;
  --err:#8e8e8e !important;
  --err-soft:rgba(142,142,142,.10) !important;
  --err-border:rgba(142,142,142,.26) !important;
  --hg:#8e8e8e !important;
  --hg-soft:rgba(142,142,142,.10) !important;
  --hg-border:rgba(142,142,142,.26) !important;
  --code-bg:#0e0e0e !important;
  --code-fg:#d0d0d0 !important;
  --shadow-xs:0 1px 1px rgba(0,0,0,.35) !important;
  --shadow-sm:0 2px 6px rgba(0,0,0,.30) !important;
  --shadow-md:0 12px 28px -20px rgba(0,0,0,.85) !important;
  --shadow-lg:0 20px 44px -28px rgba(0,0,0,.9) !important;
}

/* 背景：不再有光晕与网格 */
html[data-theme="dark"] body{background:#0b0b0b !important;background-image:none !important}
html[data-theme="dark"] body::before{display:none !important}

/* 外壳：平板结构，不发光 */
html[data-theme="dark"] .sidebar{background:#0b0b0b !important;border-right:1px solid var(--border-soft) !important;backdrop-filter:none !important}
html[data-theme="dark"] .brand-mark{
  background:#191919 !important;border:1px solid var(--border) !important;color:#b8b8b8 !important;box-shadow:none !important}
html[data-theme="dark"] .brand-name{color:var(--fg) !important}
html[data-theme="dark"] .topbar{
  background:rgba(12,12,12,.86) !important;border-bottom:1px solid var(--border-soft) !important;
  backdrop-filter:blur(10px) !important}
html[data-theme="dark"] .nav-item.active{
  background:rgba(159,159,159,.075) !important;color:var(--fg) !important}
html[data-theme="dark"] .nav-item.active::before{
  width:2px !important;background:var(--brand) !important;box-shadow:none !important}
html[data-theme="dark"] .local-label,html[data-theme="dark"] .theme-toggle{
  background:transparent !important;border-color:var(--border) !important;color:var(--muted-fg) !important}
html[data-theme="dark"] .theme-toggle:hover{border-color:var(--border-strong) !important;color:var(--fg) !important}

/* 面板：实心、10px 圆角、一条发丝线 */
html[data-theme="dark"] .card,
html[data-theme="dark"] .page-hero,
html[data-theme="dark"] .stat,
html[data-theme="dark"] .lib,
html[data-theme="dark"] .cache-item{
  background:var(--panel) !important;border:1px solid var(--border) !important;
  box-shadow:none !important;border-radius:10px !important}
html[data-theme="dark"] .card:hover,
html[data-theme="dark"] .lib:hover,
html[data-theme="dark"] .cache-item:hover,
html[data-theme="dark"] .stat:hover{
  border-color:var(--border-strong) !important;background:#181818 !important;box-shadow:none !important}
html[data-theme="dark"] .card.capability::after{display:none !important}

/* 字号与数字：单色，无渐变、无光晕 */
html[data-theme="dark"] h2.page-title,
html[data-theme="dark"] .ov-title,
html[data-theme="dark"] .db-title{
  color:var(--fg) !important;text-shadow:none !important;letter-spacing:-.02em !important}
html[data-theme="dark"] .eyebrow,html[data-theme="dark"] .ov-eyebrow{color:var(--muted-fg) !important;letter-spacing:.12em !important}
.db-title-glow{
  background:none !important;color:inherit !important;-webkit-text-fill-color:currentColor !important;
  filter:none !important;margin-left:8px !important}
html[data-theme="dark"] .stat .n,
html[data-theme="dark"] .db-kpi .n{
  background:none !important;color:var(--fg) !important;-webkit-text-fill-color:var(--fg) !important;
  font-variant-numeric:tabular-nums;}
[data-theme="dark"] .n,[data-theme="dark"] td.n{font-variant-numeric:tabular-nums}

/* 按钮：实心强调色，只在一处出现 */
html[data-theme="dark"] .btn.primary,
html[data-theme="dark"] button.primary,
html[data-theme="dark"] .hgx-primary,
html[data-theme="dark"] .lp-btn-dark,
html[data-theme="dark"] #page-overview .ov-btn.primary{
  background:var(--brand) !important;color:var(--primary-fg) !important;border:1px solid transparent !important;
  box-shadow:none !important;border-radius:8px !important}
html[data-theme="dark"] .btn.primary:hover,
html[data-theme="dark"] button.primary:hover,
html[data-theme="dark"] .hgx-primary:hover,
html[data-theme="dark"] .lp-btn-dark:hover,
html[data-theme="dark"] #page-overview .ov-btn.primary:hover{
  filter:brightness(1.08) !important;box-shadow:none !important}
html[data-theme="dark"] .btn:not(.primary),
html[data-theme="dark"] .hgx-btn,
html[data-theme="dark"] .lp-btn,
html[data-theme="dark"] #page-overview .ov-btn.ghost{
  background:transparent !important;border:1px solid var(--border) !important;color:var(--fg-secondary) !important;
  border-radius:8px !important;box-shadow:none !important}
html[data-theme="dark"] .btn:not(.primary):hover,
html[data-theme="dark"] .hgx-btn:hover,
html[data-theme="dark"] .lp-btn:hover,
html[data-theme="dark"] #page-overview .ov-btn.ghost:hover{
  background:#161616 !important;border-color:var(--border-strong) !important;color:var(--fg) !important}

/* 输入 */
html[data-theme="dark"] input:not([type=checkbox]):not([type=radio]),
html[data-theme="dark"] textarea,html[data-theme="dark"] select{
  background:#0d0d0d !important;border-color:var(--border) !important;color:var(--fg) !important;border-radius:8px !important}
html[data-theme="dark"] input:not([type=checkbox]):not([type=radio]):hover,
html[data-theme="dark"] textarea:hover,html[data-theme="dark"] select:hover{border-color:var(--border-strong) !important}
html[data-theme="dark"] input:not([type=checkbox]):not([type=radio]):focus,
html[data-theme="dark"] textarea:focus,html[data-theme="dark"] select:focus{
  border-color:var(--brand) !important;box-shadow:0 0 0 3px var(--brand-soft) !important}
html[data-theme="dark"] ::placeholder{color:var(--faint) !important}

/* 开关 */
html[data-theme="dark"] .switch-row input[type=checkbox]{
  background:#191919 !important;border-color:var(--border-strong) !important}
html[data-theme="dark"] .switch-row input[type=checkbox]:checked{
  background:var(--brand) !important;border-color:var(--brand) !important;box-shadow:none !important}

/* 表格 / 滚动条 */
html[data-theme="dark"] thead th{color:var(--muted-fg) !important;border-bottom-color:var(--border) !important;background:transparent !important}
html[data-theme="dark"] tbody td{height:42px;color:var(--fg-secondary) !important}
html[data-theme="dark"] tbody tr:hover{background:rgba(255,255,255,.028) !important}
html[data-theme="dark"] *::-webkit-scrollbar-thumb{background:rgba(255,255,255,.14) !important;background-clip:content-box !important}
html[data-theme="dark"] *::-webkit-scrollbar-thumb:hover{background:rgba(255,255,255,.24) !important;background-clip:content-box !important}
html[data-theme="dark"] ::selection{background:rgba(159,159,159,.24) !important;color:#ffffff !important}
html[data-theme="dark"] .bottom-nav{background:rgba(12,12,12,.92) !important;border-top:1px solid var(--border-soft) !important}

/* 概览：驾驶舱回到仪表盘 */
html[data-theme="dark"] #page-overview{
  --ov-bg:transparent !important;--ov-card:#0f0f0f !important;--ov-card-hi:#191919 !important;
  --ov-line:rgba(255,255,255,.085) !important;--ov-sep:rgba(255,255,255,.06) !important;
  --ov-fg:#f1f1f1 !important;--ov-fg2:#b1b1b1 !important;--ov-fg3:#797979 !important;
  --ov-accent:#9f9f9f !important;--ov-ok:#aeaeae !important;
  --ov-ico:rgba(255,255,255,.05) !important;--ov-ico-fg:#b8b8b8 !important;--ov-eyebrow:#949494 !important;
  --ov-ghost-bg:transparent !important;--ov-ghost-bd:rgba(255,255,255,.10) !important;--ov-ghost-fg:#c7c7c7 !important;
  --ov-badge-fg:#c8c8c8 !important;--ov-badge-bg:rgba(174,174,174,.10) !important;--ov-badge-bd:rgba(174,174,174,.26) !important;
  --ov-shadow:none !important;background:transparent !important}
html[data-theme="dark"] #page-overview .ov-card{
  background:var(--panel) !important;border-color:var(--border) !important;box-shadow:none !important;border-radius:10px !important}
html[data-theme="dark"] #page-overview .ov-cap{border-color:var(--border) !important}
html[data-theme="dark"] #page-overview .ov-cap-ico{box-shadow:none !important;background:rgba(255,255,255,.04) !important;color:#b8b8b8 !important}
html[data-theme="dark"] #page-overview .ov-switch-row input:checked + .ov-switch{
  background:var(--brand) !important;border-color:var(--brand) !important}
html[data-theme="dark"] #page-overview .ov-switch-row input:checked + .ov-switch::after{background:#ffffff !important}
html[data-theme="dark"] #page-overview .ov-live{
  background:transparent !important;border-color:var(--border) !important}
html[data-theme="dark"] #page-overview .ov-live .dot{color:#a8a8a8 !important}

.db-hero{
  background:var(--panel) !important;border:1px solid var(--border) !important;
  border-radius:12px !important;padding:26px 28px !important;box-shadow:none !important}
.db-hero::after{display:none !important}
.db-eyebrow{color:var(--muted-fg) !important;letter-spacing:.14em !important}
.db-pulse{width:6px;height:6px;box-shadow:0 0 0 3px rgba(174,174,174,.12) !important}
.db-title{font-size:32px !important;color:var(--fg) !important}
.db-desc{color:var(--muted-fg) !important;font-size:13.5px !important}
.db-actions .ov-updated{color:var(--faint) !important}

.db-orbit{width:118px;height:118px}
.db-orbit-ring{display:none !important}
.db-orbit-ring2{inset:8px !important;border:1px solid var(--border-strong) !important;box-shadow:none !important}
.db-orbit-core b{color:var(--fg) !important;font-size:16px !important}
.db-orbit-core small{color:var(--faint) !important;letter-spacing:.22em !important}
.db-live-dot{width:7px;height:7px;box-shadow:0 0 0 3px rgba(174,174,174,.12) !important}
.db-orbit-note{color:var(--muted-fg) !important}

.db-kpi{background:var(--panel) !important;border:1px solid var(--border) !important;
  border-radius:10px !important;padding:14px 16px !important;box-shadow:none !important}
.db-kpi::after{display:none !important}
.db-spark path{stroke:#9f9f9f !important;stroke-width:1.4 !important;filter:none !important;opacity:.65}
.db-kpi .stat-label{color:var(--muted-fg) !important}

.db-card{background:var(--panel) !important;border:1px solid var(--border) !important;
  border-radius:10px !important;padding:18px 20px !important;box-shadow:none !important}
.db-card-ico{background:rgba(255,255,255,.04) !important;border:1px solid var(--border) !important;
  color:#b8b8b8 !important;box-shadow:none !important;border-radius:8px !important}
.db-cap{background:transparent !important;border:1px solid var(--border-soft) !important;border-radius:8px !important}
.db-cap:hover{background:#191919 !important;border-color:var(--border) !important;transform:none !important}
.db-cap-ico{background:rgba(255,255,255,.04) !important;border:1px solid var(--border) !important;
  color:#b8b8b8 !important;border-radius:7px !important}
.db-cap-t{color:var(--fg) !important}
.db-cap-s{color:var(--muted-fg) !important}

/* 页头：不再用每页一条的小号大写标签 */
.page-eyebrow,.lp-eyebrow,.hgx-eyebrow{display:none !important}
#page-overview h2.ov-title::before,#page-library h1.lp-title::before,#page-hongguo h1.hgx-title::before{display:none !important}
.badge:empty{display:none !important}
h2.page-title{font-size:30px !important}
.lp-head,.hgx-head{border-bottom-color:var(--border-soft) !important}
.card-title label{background:transparent !important;border-color:var(--border) !important;color:var(--muted-fg) !important;border-radius:8px !important}
#toast{background:#191919 !important;border-color:var(--border) !important;border-radius:10px !important;box-shadow:0 18px 40px -24px #000000 !important}

/* 品牌页主按钮：id 作用域下补一次，确保填充上永远是深字 */
html[data-theme="dark"] #page-library .lp-btn-dark,
html[data-theme="dark"] #page-hongguo .hgx-primary{
  background:var(--brand) !important;border-color:var(--brand) !important;
  color:var(--primary-fg) !important;box-shadow:none !important}
html[data-theme="dark"] #page-library .lp-btn-dark:hover,
html[data-theme="dark"] #page-hongguo .hgx-primary:hover{
  background:var(--primary-hover) !important;border-color:var(--primary-hover) !important;
  color:var(--primary-fg) !important;box-shadow:none !important}

/* 红果页保留品牌红，但只落在标识与主按钮上 */
html[data-theme="dark"] #page-hongguo .hgx-hero{
  background:#141414 !important;
  border-color:rgba(142,142,142,.20) !important}
html[data-theme="dark"] #page-hongguo .hgx-hero-mark{
  background:#141414 !important;box-shadow:none !important}

@media(max-width:760px){
  .bottom-nav .nav-item{overflow:visible !important;text-overflow:clip !important;font-size:10.5px !important;letter-spacing:0 !important;
    height:60px !important;box-sizing:border-box !important;padding:5px 2px !important;gap:2px !important;line-height:1.2 !important}
  .db-title{font-size:28px !important}
}

/* ============================================================
   51. 各页精装修：一色（青）+ 分栏版式
   ============================================================ */
html[data-theme="dark"]{
  --hg:#9f9f9f !important;
  --hg-soft:rgba(159,159,159,.10) !important;
  --hg-border:rgba(159,159,159,.26) !important;
  --ok:#9f9f9f !important;
  --ok-soft:rgba(159,159,159,.10) !important;
  --ok-border:rgba(159,159,159,.26) !important;
  --warn:#cfcfcf !important;
  --warn-soft:rgba(255,255,255,.06) !important;
  --warn-border:rgba(255,255,255,.18) !important;
}
html[data-theme="dark"] .db-live-dot,
html[data-theme="dark"] .db-pulse,
html[data-theme="dark"] .ov-live .dot::before,
html[data-theme="dark"] .dot.ok,
html[data-theme="dark"] .hgx-badge.ok::before{
  background:var(--brand) !important;box-shadow:none !important}
html[data-theme="dark"] .danger{
  background:transparent !important;border:1px solid var(--border) !important;color:var(--fg-secondary) !important}
html[data-theme="dark"] .danger:hover{
  background:#161616 !important;border-color:var(--border-strong) !important;color:var(--fg) !important}
html[data-theme="dark"] .pill.off,
html[data-theme="dark"] .hg-pill.off{
  background:transparent !important;border-color:var(--border) !important;color:var(--muted-fg) !important}
html[data-theme="dark"] #page-hongguo{
  --hg:#9f9f9f !important;
  --hg-soft:rgba(159,159,159,.10) !important;
  --hg-border:rgba(159,159,159,.26) !important}

/* 红果也收进同一色，不再单独发红 */
html[data-theme="dark"] #page-hongguo .hgx-hero{
  background:#141414 !important;
  border-color:var(--border) !important}
html[data-theme="dark"] #page-hongguo .hgx-hero-mark{
  background:#141414 !important}

@media(min-width:1080px){
  #page-sources.active,#page-playback.active,#page-search.active,#page-network.active,
  #page-data.active,#page-about.active,#page-importsub.active{
    display:grid;grid-template-columns:repeat(12,minmax(0,1fr));gap:16px;align-items:start}
  #page-sources.active > *,#page-playback.active > *,#page-search.active > *,
  #page-network.active > *,#page-data.active > *,#page-about.active > *,#page-importsub.active > *{
    grid-column:1/-1;min-width:0;margin:0 !important}
  #page-sources.active > .page-title,#page-playback.active > .page-title,#page-search.active > .page-title,
  #page-network.active > .page-title,#page-data.active > .page-title,#page-importsub.active > .page-title{
    margin-bottom:0 !important}
  #page-sources.active > .page-desc,#page-playback.active > .page-desc,#page-network.active > .page-desc,
  #page-data.active > .page-desc{margin-bottom:2px !important}

  #page-sources.active > .src-policy-card,
  #page-sources.active > .src-weight-card{grid-column:span 6}
  #page-sources.active > .src-health-card{grid-column:1/-1}

  #page-playback.active > .play-lines-card{grid-column:span 7}
  #page-playback.active > .play-adf-card{grid-column:span 5}

  #page-search.active > .search-inject-card{grid-column:span 5}
  #page-search.active > .search-filter-card{grid-column:span 7}

  #page-network.active > .net-sub-card,
  #page-network.active > .net-src-card{grid-column:span 6}
  #page-network.active > .net-upd-card{grid-column:1/-1}

  #page-data.active{grid-template-columns:minmax(0,1.55fr) minmax(340px,.85fr)}
  #page-data.active > .data-online-card{grid-column:1}
  #page-data.active > .data-cache-card{grid-column:2}

  #page-about.active{grid-template-columns:minmax(0,1.5fr) minmax(380px,.95fr)}
  #page-about.active > .page-eyebrow{grid-column:1/-1;grid-row:1}
  #page-about.active > .page-title{grid-column:1/-1;grid-row:2}
  #page-about.active > .page-desc{grid-column:1/-1;grid-row:3}
  #page-about.active > .about-intro-card{grid-column:1;grid-row:4}
  #page-about.active > .about-tmdb-card{grid-column:1;grid-row:5}
  #page-about.active > .about-donate-card{grid-column:2;grid-row:4/span 2}
  #page-about.active > .card:last-child{grid-column:1/-1;grid-row:6}

  #page-importsub.active > .sub-import-card{grid-column:span 7}
  #page-importsub.active > .sub-drpy-card{grid-column:span 5}
}

/* 卡片内部：让右栏窄卡也能排得下 */
#page-data .data-cache-card .btn-row{display:grid;grid-template-columns:1fr;gap:8px;margin-top:14px !important}
#page-data .data-cache-card .btn-row .danger{width:100%;justify-content:center;height:34px}
#page-about .about-donate-card img{width:140px !important;height:160px !important}
#page-about .about-donate-card [style*="height:260px"]{height:184px !important}
#page-importsub #subText{height:150px !important;min-height:150px !important}
#page-importsub .sub-import-card .card-sub{max-width:70ch}

/* ============================================================
   52. 控制台硬件语言：机架面板 + 仪表页头 + 等宽读数
   —— 科技感来自结构与字体，不靠光晕和网格。
   ============================================================ */
html[data-theme="dark"]{
  --mono:ui-monospace,"SFMono-Regular","Cascadia Mono","JetBrains Mono",Consolas,monospace;
}
:root{--mono:ui-monospace,"SFMono-Regular","Cascadia Mono","JetBrains Mono",Consolas,monospace}
html:not([data-theme="dark"]) .tb-meta{display:none}
html[data-theme="dark"] .topbar{
  height:52px !important;
  background:#141414 !important;
  border-bottom:1px solid rgba(159,159,159,.14) !important;
  box-shadow:0 1px 0 rgba(0,0,0,.5) !important}

/* 顶栏读数：主机 / 内核 / 状态 */
.tb-meta{display:flex;align-items:stretch;height:28px;border:1px solid var(--border);
  border-radius:4px;overflow:hidden;background:#0e0e0e;margin-left:auto}
.tb-cell{display:flex;align-items:center;gap:7px;padding:0 10px;border-left:1px solid var(--border-soft)}
.tb-cell:first-child{border-left:0}
.tb-cell em{font-family:var(--mono);font-style:normal;font-size:8.5px;letter-spacing:.16em;color:var(--faint)}
.tb-cell b{font-family:var(--mono);font-size:10.5px;font-weight:500;color:var(--fg-secondary);letter-spacing:.01em}
.tb-cell b.ok{color:var(--brand)}
.tb-cell b.wait{color:var(--muted-fg)}
@media(max-width:1240px){.tb-cell:nth-child(2){display:none}}
@media(max-width:1080px){.tb-meta{display:none}}

/* 页头：通道标签 + 量尺分隔 */
html[data-theme="dark"] .page-eyebrow,
html[data-theme="dark"] .lp-eyebrow,
html[data-theme="dark"] .hgx-eyebrow{
  display:inline-flex !important;align-items:center;gap:7px;
  font-family:var(--mono);font-size:9px !important;font-weight:500 !important;
  letter-spacing:.18em !important;color:var(--brand) !important;opacity:.9;
  margin:0 0 10px !important}
html[data-theme="dark"] .page-eyebrow::before,
html[data-theme="dark"] .lp-eyebrow::before,
html[data-theme="dark"] .hgx-eyebrow::before{
  content:"";width:5px;height:5px;background:var(--brand);border-radius:0;opacity:.85}
html[data-theme="dark"] h2.page-title{
  font-size:27px !important;letter-spacing:-.03em !important;font-weight:650 !important}
html[data-theme="dark"] .page-desc{
  position:relative;padding-bottom:15px !important;border-bottom:1px solid var(--border) !important}
html[data-theme="dark"] .page-desc::after,
html[data-theme="dark"] .hgx-desc::after,
html[data-theme="dark"] .lp-sub::after{
  content:"";position:absolute;left:0;bottom:-1px;width:100%;height:4px;
  background:repeating-#141414;
  opacity:.5;pointer-events:none}
html[data-theme="dark"] .hgx-desc,
html[data-theme="dark"] .lp-sub{
  position:relative;padding-bottom:14px !important;border-bottom:1px solid var(--border) !important}

/* 机架面板：整条标题栏 + 内嵌读数区 */
html[data-theme="dark"] .page > .card{
  padding:0 !important;border-radius:8px !important;
  background:#121212 !important;border-color:rgba(255,255,255,.085) !important;
  box-shadow:inset 0 1px 0 rgba(255,255,255,.04),0 2px 0 rgba(0,0,0,.32) !important}
html[data-theme="dark"] .page > .card > .card-title{
  margin:0 !important;padding:11px 16px !important;min-height:40px;height:auto !important;
  max-height:none !important;overflow:visible !important;align-content:flex-start;
  background:#141414 !important;
  border-bottom:1px solid var(--border) !important;border-radius:7px 7px 0 0;
  font-family:var(--mono),system-ui,sans-serif;font-size:12px !important;font-weight:600 !important;
  letter-spacing:.01em;color:var(--fg) !important;
  display:flex;align-items:center;gap:10px;flex-wrap:wrap}
html[data-theme="dark"] .page > .card > *:not(.card-title){margin-left:20px;margin-right:20px}
html[data-theme="dark"] .page > .card > *:not(.card-title):first-of-type{margin-top:14px}
html[data-theme="dark"] .page > .card > *:last-child{margin-bottom:18px}
html[data-theme="dark"] .page > .card > table{margin-top:2px}
html[data-theme="dark"] .page > .card > .card-title > .hint{
  flex:0 1 auto;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;
  font-weight:400 !important;color:var(--faint) !important;margin:0 !important}
#page-data .data-cache-card .card-title{flex-wrap:nowrap}
#page-data .data-cache-card .card-title .hint{display:none}

/* 红果页同款机架卡：标题栏通条 */
html[data-theme="dark"] #page-hongguo .hgx-card{
  padding:0 !important;border-radius:8px !important;overflow:hidden;
  background:#121212 !important;border-color:rgba(255,255,255,.085) !important;
  box-shadow:inset 0 1px 0 rgba(255,255,255,.04),0 2px 0 rgba(0,0,0,.32) !important}
html[data-theme="dark"] #page-hongguo .hgx-card-head{
  margin:0 !important;padding:11px 16px !important;min-height:40px;
  background:#141414 !important;
  border-bottom:1px solid var(--border) !important;align-items:center !important}
html[data-theme="dark"] #page-hongguo .hgx-card-title{
  font-family:var(--mono),system-ui,sans-serif;font-size:12px !important;font-weight:600 !important}
html[data-theme="dark"] #page-hongguo .hgx-card-sub{font-size:10.5px !important;color:var(--faint) !important}
html[data-theme="dark"] #page-hongguo .hgx-card > *:not(.hgx-card-head){margin-left:20px;margin-right:20px}
html[data-theme="dark"] #page-hongguo .hgx-card > .hgx-field:first-of-type{margin-top:16px}
html[data-theme="dark"] #page-hongguo .hgx-card > *:last-child{margin-bottom:18px}
html[data-theme="dark"] #page-hongguo .hgx-k{
  font-family:var(--mono),system-ui,sans-serif;font-size:10px !important;letter-spacing:.06em;
  color:var(--faint) !important;text-transform:none}
html[data-theme="dark"] #page-hongguo .hgx-v,
html[data-theme="dark"] #page-hongguo .hgx-num input{font-variant-numeric:tabular-nums}

/* 概览卡与媒体库表：同一套机架面板 */
html[data-theme="dark"] #page-overview .ov-card{
  padding:20px !important;border-radius:8px !important;background:#121212 !important;
  border-color:rgba(255,255,255,.085) !important;
  box-shadow:inset 0 1px 0 rgba(255,255,255,.04),0 2px 0 rgba(0,0,0,.32) !important}
html[data-theme="dark"] #page-overview .ov-card-head,
html[data-theme="dark"] #page-overview .db-caps-head{
  margin:-20px -20px 14px !important;padding:11px 16px !important;min-height:40px;
  background:#141414 !important;
  border-bottom:1px solid var(--border) !important;border-radius:7px 7px 0 0 !important}
html[data-theme="dark"] #page-overview .ov-card-title{font-family:var(--mono),system-ui,sans-serif;font-size:12px !important}
html[data-theme="dark"] .lp-tablewrap{
  background:#121212 !important;border:1px solid rgba(255,255,255,.085) !important;
  border-radius:8px !important;overflow:hidden;
  box-shadow:inset 0 1px 0 rgba(255,255,255,.04),0 2px 0 rgba(0,0,0,.32) !important}
html[data-theme="dark"] .lp-table thead th{
  font-family:var(--mono),system-ui,sans-serif !important;font-size:10px !important;
  letter-spacing:.12em !important;height:32px;background:#161616 !important;
  color:var(--muted-fg) !important;border-bottom:1px solid var(--border) !important}
html[data-theme="dark"] .lp-table tbody td{
  font-family:var(--mono),system-ui,sans-serif !important;font-size:12px !important;
  height:40px !important;border-bottom:1px solid rgba(255,255,255,.05) !important}
html[data-theme="dark"] .lp-toolbar{
  background:#0e0e0e !important;border:1px solid var(--border) !important;
  border-radius:6px !important;padding:6px 10px !important;margin-bottom:10px}

/* 开关：未选中也要看得出是轨道 */
html[data-theme="dark"] .switch-row input[type=checkbox]{
  background:#141414,#323232 !important;
  border-color:rgba(255,255,255,.30) !important;
  box-shadow:inset 0 1px 2px rgba(0,0,0,.7) !important}
html[data-theme="dark"] .switch-row input[type=checkbox]::after{display:none !important}
html[data-theme="dark"] .switch-row input[type=checkbox]:checked{
  background:#141414 !important;
  border-color:var(--brand) !important}

/* 关于：捐赠栏与条款 */
#page-about .about-donate-card .card-title{justify-content:flex-start !important}
#page-about .about-donate-card .card-sub{text-align:left}
@media(min-width:1080px){
  #page-about > .card:last-child .stack{
    display:block !important;column-count:2;column-gap:40px}
  #page-about > .card:last-child .stack > div{
    break-inside:avoid;margin:0 0 14px}
}
@media(max-width:720px){
  html[data-theme="dark"] .page > .card > .card-title{
    padding:10px 12px !important;gap:8px;display:block !important}
  html[data-theme="dark"] .page > .card > .card-title > *{vertical-align:middle}
  html[data-theme="dark"] .page > .card > .card-title input:not([type=file]){
    display:block !important;width:100% !important;max-width:none !important;margin:8px 0 0 !important}
  html[data-theme="dark"] .page > .card > *:not(.card-title){
    margin-left:14px;margin-right:14px}
  html[data-theme="dark"] .page > .card > .card-title .small,
  html[data-theme="dark"] .page > .card > .card-title .btn-sm{
    height:28px;font-size:11px;padding:0 9px;margin-top:8px}
}

/* 表单：下沉槽位 + 小半径 */
html[data-theme="dark"] .page input:not([type=checkbox]):not([type=radio]),
html[data-theme="dark"] .page textarea,
html[data-theme="dark"] .page select{
  height:34px !important;border-radius:5px !important;background:#0e0e0e !important;
  border-color:rgba(255,255,255,.09) !important;
  box-shadow:inset 0 1px 2px rgba(0,0,0,.45) !important}
html[data-theme="dark"] .page input:not([type=checkbox]):not([type=radio]):focus,
html[data-theme="dark"] .page textarea:focus,
html[data-theme="dark"] .page select:focus{
  border-color:var(--brand) !important;box-shadow:0 0 0 2px rgba(159,159,159,.16) !important}
html[data-theme="dark"] .page button:not(.nav-item),
html[data-theme="dark"] .page .btn-sm{border-radius:5px !important}

/* 表格：仪器读数密度 */
html[data-theme="dark"] thead th{
  font-family:var(--mono),system-ui,sans-serif !important;font-size:10px !important;
  font-weight:500 !important;letter-spacing:.12em !important;height:32px;
  padding:6px 12px !important;color:var(--muted-fg) !important;background:#0d0d0d !important;
  border-bottom:1px solid var(--border) !important}
html[data-theme="dark"] tbody td{
  font-family:var(--mono),system-ui,sans-serif !important;font-size:12px !important;
  height:38px !important;padding:8px 12px !important;
  border-bottom:1px solid rgba(255,255,255,.05) !important}
html[data-theme="dark"] tbody tr:hover{background:rgba(159,159,159,.035) !important}

/* ============================================================
   53. v4 布局重做：浅灰画布 + 白卡片 + 统一页头 + 去装饰
   —— 侧栏竖排导航收窄精修；全站内容宽度与卡片节奏统一；
   概览收敛为常规页头卡；表格回常规大小写。
   ============================================================ */

/* --- 画布与外壳 --- */
:root{--bg:#f7f7f7;--sidebar-w:236px;--topbar-h:52px}
html{background:#f7f7f7 !important}
body{background:#f7f7f7 !important}
body::before{display:none !important}
.sidebar{background:#ffffff !important;border-right:1px solid var(--border) !important}
.topbar{height:52px !important;background:rgba(255,255,255,.94) !important;border-bottom:1px solid var(--border) !important}
.main{background:transparent !important}

/* --- 侧栏精修 --- */
.brand{padding:6px 10px 18px;gap:9px}
.brand-mark{width:30px;height:30px;border-radius:8px}
.brand-mark svg.icon{width:17px;height:17px}
.brand-name{font-size:13.5px}
.brand-sub{display:none !important}
.nav-group-label{font-size:10.5px;letter-spacing:.08em;padding:14px 10px 5px;color:var(--faint)}
.nav-item{padding:8px 10px;font-size:13px;border-radius:8px}
.nav-item svg.icon{width:16px;height:16px}
.nav-item.active{background:#f0f0f0 !important;color:var(--fg) !important}
.nav-item.active svg.icon{color:var(--fg) !important}
.nav-item.active::before{width:2px;height:18px;background:#090909;box-shadow:none !important}
.sidebar-foot{padding:12px 10px 2px;gap:4px}

/* --- 内容区：全站统一宽度（含概览） --- */
.content{max-width:1240px !important;padding:28px 32px 56px !important}
body:has(.page.active#page-overview) .content{max-width:1240px !important;padding:28px 32px 56px !important}
#page-overview{padding:0 0 40px !important;background:transparent !important}

/* --- 统一页头：去 eyebrow，标题收敛 --- */
.page-eyebrow,.lp-eyebrow,.hgx-eyebrow,.db-eyebrow{display:none !important}
h2.page-title,.lp-title,.hgx-title{
  font-size:22px !important;font-weight:650 !important;letter-spacing:-.02em !important;
  line-height:1.3 !important;color:var(--fg) !important;margin:0 0 6px !important;text-shadow:none !important}
.page-desc,.lp-sub,.hgx-desc{
  font-size:13px !important;color:var(--muted-fg) !important;margin:0 0 20px !important;
  max-width:70ch !important;padding-bottom:0 !important;border-bottom:0 !important}
.page-desc::after,.hgx-desc::after,.lp-sub::after{display:none !important}
.page-head{margin-bottom:16px !important}
.lp-head,.hgx-head{padding-bottom:14px !important;margin-bottom:18px !important}

/* --- 卡片节奏统一 --- */
.card{border-radius:12px !important;padding:20px !important;box-shadow:none !important;
  background:var(--panel) !important;border:1px solid var(--border) !important}
.card:hover{background:var(--panel) !important;border-color:var(--border-strong) !important}
.card-title{font-size:13.5px !important;color:var(--fg) !important;margin-bottom:4px !important}
.card-sub{font-size:12.5px !important;color:var(--muted-fg) !important}
.db-card,.db-kpi,.stat{
  background:var(--panel) !important;border:1px solid var(--border) !important;
  border-radius:12px !important;box-shadow:none !important}
.db-card{padding:20px !important}

/* --- 概览：hero 收敛为页头卡，orbit 缩成状态徽章 --- */
.db-hero{padding:22px 24px !important;border-radius:12px !important;
  background:var(--panel) !important;border:1px solid var(--border) !important;box-shadow:none !important}
.db-hero::after{display:none !important}
.db-title{font-size:24px !important;color:var(--fg) !important;font-weight:650 !important}
.db-title-glow{margin-left:6px !important}
.db-desc{font-size:13px !important;color:var(--muted-fg) !important}
.db-hero-r{gap:6px}
.db-orbit{width:86px;height:86px}
.db-orbit-ring,.db-orbit-ring2{display:none !important}
.db-orbit-note{display:none !important}
.db-orbit-core b{font-size:14px !important;color:var(--fg) !important}
.db-live-dot{width:7px;height:7px}
.db-kpis{gap:12px !important;margin-top:12px !important}
.db-kpi{padding:16px 18px !important;border-radius:12px !important}
.db-kpi::after{display:none !important}
.db-spark{display:none !important}
.db-kpi .n{font-size:24px;font-weight:650;color:var(--fg)}
.db-cap{background:transparent !important;border:1px solid var(--border) !important;border-radius:10px !important}
.db-cap:hover{background:var(--subtle) !important;border-color:var(--border-strong) !important;transform:none !important}
.db-cap-ico,.db-card-ico{background:var(--subtle) !important;border:1px solid var(--border) !important;color:var(--muted-fg) !important;box-shadow:none !important}

/* --- 表格：常规大小写 + 浅灰表头 --- */
thead th{font-size:11.5px !important;font-weight:600 !important;letter-spacing:.03em !important;
  text-transform:none !important;color:var(--muted-fg) !important;background:var(--subtle) !important;
  padding:9px 12px !important;border-bottom:1px solid var(--border) !important}
tbody td{padding:10px 12px !important;font-size:13px !important;
  color:var(--fg-secondary) !important;border-bottom:1px solid var(--border-soft) !important}
tbody tr:hover{background:var(--subtle) !important}

/* --- 弹层与浮层回到亮色 --- */
.lv-box,.modal-box,.dlg{background:var(--panel) !important;border:1px solid var(--border) !important;
  border-radius:14px !important;color:var(--fg) !important;
  box-shadow:0 24px 60px -32px rgba(9,9,9,.28) !important}
#toast{background:rgba(20,20,20,.95) !important;border:1px solid rgba(255,255,255,.12) !important;color:#f5f5f5 !important;border-radius:10px !important}

/* --- 细节：分隔线虚线统一实线 --- */
.db-live-kv .ov-row{border-bottom:1px solid var(--border-soft) !important}

@media(max-width:860px){
  .db-title{font-size:20px !important}
  .db-orbit{width:72px;height:72px}
}

</style>



<script>/* 固定深色主题：已移除黑白切换 */</script>
</head>
<body>
<div class="layout">
  <aside class="sidebar">
    <div class="brand">
      <div class="brand-mark" aria-hidden="true"><svg class="icon" viewBox="0 0 24 24"><rect x="3" y="5" width="18" height="14" rx="2"/><path d="M7 5v14M17 5v14M3 9h4M3 15h4M17 9h4M17 15h4M10 10l5 2-5 2z"/></svg></div>
      <div><div class="brand-name">影视扩展</div><div class="brand-sub">本地影视管理</div></div>
    </div>
    <nav class="nav" id="nav" aria-label="管理导航"></nav>
    <div class="sidebar-foot">
      <span id="globalState" class="dot wait">检测中…</span>
      <div class="version" id="globalCache">v—</div>
    </div>
  </aside>

  <main class="main">
    <header class="topbar">
      <div class="mobile-brand"><span class="brand-mark" aria-hidden="true"><svg class="icon" viewBox="0 0 24 24"><rect x="3" y="5" width="18" height="14" rx="2"/><path d="M7 5v14M17 5v14M3 9h4M3 15h4M17 9h4M17 15h4M10 10l5 2-5 2z"/></svg></span>影视扩展</div>
      <div class="breadcrumb"><span>影视扩展</span><span>/</span><strong id="currentPageName">概览</strong></div>

      <div class="topbar-right">
        <div class="tb-meta" aria-label="节点读数">
          <span class="tb-cell"><em>NODE</em><b id="tbNode">—</b></span>
          <span class="tb-cell"><em>CORE</em><b id="tbVer">v—</b></span>
          <span class="tb-cell"><em>STATE</em><b id="tbState" class="wait">WAIT</b></span>
        </div>
        <div class="local-label"><svg class="icon" viewBox="0 0 24 24"><rect x="3" y="4" width="18" height="14" rx="2"/><path d="M8 22h8M12 18v4"/></svg>本机 NAS</div>
      </div>
    </header>
    <div class="content">

    <!-- ============ 概览 ============ -->
    <section class="page active" id="page-overview">
      <div class="db-hero">
        <div class="db-hero-l">
          <div class="db-eyebrow"><span class="db-pulse"></span>OVERVIEW / 运行概览</div>
          <h1 class="db-title">影视扩展<span class="db-title-glow">控制台</span></h1>
          <p class="db-desc">接管状态、实时播放诊断与来源统计，一屏掌握当前节点。</p>
          <div class="db-actions">
            <span class="ov-updated" id="ovUpdated">更新于 &#8212;</span>
            <button type="button" class="ov-btn ghost" id="ovRefresh"><svg viewBox="0 0 24 24"><path d="M21 12a9 9 0 1 1-2.64-6.36"/><path d="M21 3.6V9h-5.4"/></svg>刷新状态</button>
            <button type="button" class="ov-btn primary" id="ovGotoHongguo"><svg viewBox="0 0 24 24"><path d="M5 12h14"/><path d="m13 6 6 6-6 6"/></svg>打开红果短剧</button>
          </div>
        </div>
        <div class="db-hero-r">
          <div class="db-orbit">
            <span class="db-orbit-ring"></span>
            <span class="db-orbit-ring2"></span>
            <div class="db-orbit-core">
              <span class="db-live-dot" id="dbStatusDot"></span>
              <b id="dbStatusText">接管中</b>
              <small>TAKEOVER</small>
            </div>
          </div>
          <div class="db-orbit-note">插件接管层运行正常</div>
        </div>
      </div>

      <div class="db-kpis">
        <div class="db-kpi card stat">
          <div class="db-kpi-top"><span class="stat-label">启用资源站</span>
            <svg class="db-spark" viewBox="0 0 96 28" preserveAspectRatio="none"><path d="M1 22 12 19 23 21 34 13 45 16 56 9 67 12 78 6 96 8"/></svg>
          </div>
          <div class="n" id="ovSrcN">-</div><div class="stat-meta" id="ovSrcMeta">正在读取配置</div>
        </div>
        <div class="db-kpi card stat">
          <div class="db-kpi-top"><span class="stat-label">已缓存在线条目</span>
            <svg class="db-spark" viewBox="0 0 96 28" preserveAspectRatio="none"><path d="M1 24 12 22 23 17 34 19 45 12 56 14 67 8 78 10 96 4"/></svg>
          </div>
          <div class="n" id="ovCacheN">-</div><div class="stat-meta">本地在线内容索引</div>
        </div>
        <div class="db-kpi card stat">
          <div class="db-kpi-top"><span class="stat-label">热门榜单条目</span>
            <svg class="db-spark" viewBox="0 0 96 28" preserveAspectRatio="none"><path d="M1 18 12 20 23 14 34 15 45 10 56 12 67 7 78 9 96 5"/></svg>
          </div>
          <div class="n" id="ovHotN">-</div><div class="stat-meta" id="ovHotBreakdown">电影 · 剧集 · 动漫 · 综艺</div>
        </div>
        <div class="db-kpi card stat">
          <div class="db-kpi-top"><span class="stat-label">海量库可用类目</span>
            <svg class="db-spark" viewBox="0 0 96 28" preserveAspectRatio="none"><path d="M1 23 12 18 23 20 34 12 45 15 56 10 67 13 78 7 96 6"/></svg>
          </div>
          <div class="n" id="ovCatN">-</div><div class="stat-meta">电影 · 剧集 · 动漫 · 综艺</div>
        </div>
      </div>
      <div class="hint stats-note" id="ovHotMeta"></div>

      <div class="db-grid">
        <div class="db-main">
          <section class="ov-card db-card db-live-card">
            <div class="ov-card-head">
              <div class="db-card-head-l">
                <span class="db-card-ico"><svg viewBox="0 0 24 24"><path d="M3 12h4l2-6 4 12 2-6h6"/></svg></span>
                <div>
                  <h3 class="ov-card-title">实时播放诊断</h3>
                  <p class="ov-card-sub">轮询当前活跃播放会话，定位设备与来源</p>
                </div>
              </div>
              <div class="ov-diag-actions">
                <span class="ov-live" id="ovLiveToggle" title="展开/收起详细活动记录"><span class="dot ok" id="livePulse"><span id="liveState">实时</span></span></span>
                <a href="#" id="liveCopy" class="ov-icon" title="复制诊断" aria-label="复制诊断"><svg viewBox="0 0 24 24"><rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2"/></svg></a>
                <a href="#" id="liveClear" class="ov-icon" title="清空实时记录" aria-label="清空实时记录"><svg viewBox="0 0 24 24"><path d="M4 7h16M9 7V4h6v3M7 7l1 14h8l1-14M10 11v6M14 11v6"/></svg></a>
              </div>
            </div>
            <div class="ov-kv db-live-kv" id="liveDevices"><div class="ov-row"><span>读取中</span><strong>—</strong></div></div>
            <div class="ov-concl" id="liveSummary"><b>诊断结论：</b>正在读取最近播放活动…</div>
            <div id="liveDiagnosis"></div>
            <div class="ov-detail" id="ovLiveDetail" style="display:none"></div>
          </section>

          <section class="ov-card db-card" id="takeoverCard">
            <div class="ov-card-head inline">
              <div class="db-card-head-l">
                <span class="db-card-ico"><svg viewBox="0 0 24 24"><path d="M12 3v4M12 17v4M3 12h4M17 12h4"/><circle cx="12" cy="12" r="4"/></svg></span>
                <div>
                  <h3 class="ov-card-title">插件接管</h3>
                  <p class="ov-card-sub">关闭后飞牛影视恢复原生行为，不再注入在线资源</p>
                </div>
              </div>
              <span class="ov-badge" id="takeoverBadge">已接管</span>
            </div>
            <label class="ov-switch-row">
              <input type="checkbox" id="takeoverEnabled" checked onchange="toggleTakeover(this)"/>
              <span class="ov-switch" aria-hidden="true"></span>
              <span class="ov-switch-label">启用插件接管</span>
            </label>
            <div class="ov-sep"></div>
            <div class="ov-card-foot">
              <span id="takeoverLast">上次切换：&#8212;</span>
              <a href="#" class="ov-link" id="takeoverLogLink">查看接管日志</a>
            </div>
            <div class="ov-hint" id="takeoverHint"></div>
          </section>
        </div>

        <aside class="db-side">
          <section class="ov-card db-card db-caps-card">
            <div class="db-card-head-l db-caps-head">
              <span class="db-card-ico"><svg viewBox="0 0 24 24"><path d="M12 3 4 7v6c0 4.5 3.4 7.4 8 8 4.6-.6 8-3.5 8-8V7l-8-4Z"/><path d="m8.5 12 2.4 2.4 4.6-4.8"/></svg></span>
              <div>
                <h3 class="ov-card-title">能力清单</h3>
                <p class="ov-card-sub">当前版本已启用的在线资源与红果能力</p>
              </div>
            </div>
            <div class="db-caps">
              <div class="db-cap">
                <span class="db-cap-ico"><svg viewBox="0 0 24 24"><circle cx="11" cy="11" r="7"/><path d="M16.5 16.5 21 21"/></svg></span>
                <div><div class="db-cap-t">在线资源搜索</div><div class="db-cap-s">飞牛原生搜索注入【在线】标记结果</div></div>
              </div>
              <div class="db-cap">
                <span class="db-cap-ico"><svg viewBox="0 0 24 24"><path d="M3 12c3-6 6 6 9 0s6 6 9 0"/></svg></span>
                <div><div class="db-cap-t">红果短剧接管</div><div class="db-cap-s">单一接管层同时提供在线资源与红果短剧</div></div>
              </div>
              <div class="db-cap">
                <span class="db-cap-ico"><svg viewBox="0 0 24 24"><path d="M4 12h14"/><path d="m13 7 5 5-5 5"/></svg></span>
                <div><div class="db-cap-t">线路自动选择</div><div class="db-cap-s">最快线路优先，失败自动降级</div></div>
              </div>
              <div class="db-cap">
                <span class="db-cap-ico"><svg viewBox="0 0 24 24"><path d="M8 6h13M8 12h13M8 18h13"/><path d="M3.5 6h.01M3.5 12h.01M3.5 18h.01"/></svg></span>
                <div><div class="db-cap-t">缓存与榜单</div><div class="db-cap-s">搜索、图表、目录多级缓存</div></div>
              </div>
            </div>
          </section>
        </aside>
      </div>
    </section>

    <!-- ============ 虚拟媒体库 ============ -->
    <section class="page" id="page-library">
      <div class="lp-head">
        <div>
          <div class="lp-eyebrow">CONTENT / 内容</div>
          <h1 class="lp-title">媒体库</h1>
          <p class="lp-sub" id="lpSummary">正在读取媒体库状态…</p>
        </div>
      </div>

      <div class="lv-seg" id="lvSeg">
        <button type="button" data-view="list" class="on">库列表</button>
        <button type="button" data-view="config">在线库配置</button>
        <button type="button" data-view="order">显示与排序</button>
        <button type="button" data-view="acl">观看权限</button>
      </div>

      <!-- ① 库列表 -->
      <div class="lv-view" id="lvViewList">
        <div class="lp-toolbar">
          <div class="lp-tabs" id="lpTabs">
            <button class="lp-tab is-on" data-f="all">全部 <em id="lpCAll">0</em></button>
            <button class="lp-tab" data-f="on">已启用 <em id="lpCOn">0</em></button>
            <button class="lp-tab" data-f="off">已停用 <em id="lpCOff">0</em></button>
            <button class="lp-tab" data-f="err">异常 <em id="lpCErr">0</em></button>
          </div>
          <button type="button" class="lp-btn lp-btn-dark" id="lpSyncAllBtn" onclick="lpSyncAll()">同步全部</button>
        </div>
        <div class="lp-tablewrap">
          <table class="lp-table">
            <thead><tr><th>名称</th><th>类型</th><th>条目</th><th>最近同步</th><th>状态</th></tr></thead>
            <tbody id="lpBody"><tr><td colspan="5" class="lp-empty">正在读取媒体库…</td></tr></tbody>
          </table>
          <div class="lp-pager"><span id="lpRange">—</span><div class="lp-pages" id="lpPages"></div></div>
        </div>
      </div>

      <!-- ② 在线库配置 -->
      <div class="lv-view" id="lvViewConfig" hidden>
        <div class="lv-cfg">
          <div class="card lv-card">
            <div class="lv-card-h"><span class="t">热门四库</span><span class="lv-tag" id="hotBadge">—</span></div>
            <p class="lv-desc">按豆瓣榜单生成电影 / 剧集 / 动漫 / 综艺四张库卡，榜单后台定时刷新、打开即读缓存；点进某部片时才实时搜索资源站解析。</p>
            <div class="lib-grid" id="hotLibs"></div>
            <label class="lv-key">
              <span class="k">榜单刷新间隔（小时）</span>
              <input type="number" id="hotInterval" min="1" max="24" step="1"/>
            </label>
            <div class="lv-note" id="hotStatus">等待加载状态…</div>
            <div class="lv-foot">
              <label class="lv-inline"><input type="checkbox" id="hotEnabled"/><span>在影视端显示</span></label>
              <span class="grow"></span>
              <button class="lp-btn" onclick="refreshHot()">立即刷新</button>
              <button class="lp-btn lp-btn-dark" onclick="saveHotCfg()">保存设置</button>
            </div>
          </div>
          <div class="card lv-card">
            <div class="lv-card-h"><span class="t">海量四库</span><span class="lv-tag" id="catBadge">—</span></div>
            <p class="lv-desc">按分类深翻各资源站，跨源聚合成电影 / 剧集 / 动漫 / 综艺四库，条目量远大于热门库，适合直接逛片。</p>
            <div class="lib-grid" id="catLibs"></div>
            <div class="lv-key"><span class="k">覆盖分类</span><span class="v">电影 / 剧集 / 动漫 / 综艺</span></div>
            <div class="lv-note">分类路由建立后自动出现；个别站源异常时该站条目会暂时缺片，恢复后自动补齐。</div>
            <div class="lv-foot">
              <label class="lv-inline"><input type="checkbox" id="catEnabled"/><span>在影视端显示</span></label>
              <span class="grow"></span>
              <button class="lp-btn lp-btn-dark" onclick="saveCatCfg()">保存设置</button>
            </div>
          </div>
          <div class="card lv-card">
            <div class="lv-card-h"><span class="t">T4 选片</span><span class="lv-tag" id="t4Badge">—</span></div>
            <p class="lv-desc">来自 T4 插件源的精选片单库，此处只控制影视端是否展示，不影响插件内的采集与播放。</p>
            <div class="lib-grid" id="t4Libs"></div>
            <div class="lv-key"><span class="k">数据来源</span><span class="v">T4 插件源</span></div>
            <div class="lv-note">开关变更即时保存，无需再点按钮。</div>
            <div class="lv-foot">
              <label class="lv-inline"><input type="checkbox" id="t4Enabled" onchange="saveT4Cfg()"/><span>在影视端显示</span></label>
            </div>
          </div>
        </div>
      </div>

      <!-- ③ 显示与排序 -->
      <div class="lv-view" id="lvViewOrder" hidden>
        <div class="card lv-card">
          <div class="lv-bar">
            <span class="t">整体插入位置</span>
            <select id="libPlacement" onchange="onPlacementChange()">
              <option value="front">放在本地媒体库之前</option>
              <option value="back">放在本地媒体库之后</option>
              <option value="after">插到指定本地库之后</option>
            </select>
            <label id="anchorWrap" class="lv-inline" style="display:none">
              <span>锚定本地库</span>
              <select id="libAnchor" onchange="savePlacement()"></select>
            </label>
            <span class="grow"></span>
            <span class="lv-note">拖动左侧把手调整顺序，松手即保存</span>
          </div>
          <div class="lv-list" id="libManage"></div>
        </div>
      </div>

      <!-- ④ 观看权限 -->
      <div class="lv-view" id="lvViewAcl" hidden>
        <div class="card lv-card">
          <div class="lv-acl-title">子账号观看权限</div>
          <p class="lv-desc lv-acl-desc">飞牛影视支持多账号登录。可为孩子/家人账号单独勾选可见媒体库；未单独配置的账号按下方默认策略。被限制的账号搜索时只出本地结果，不会误点播在线片源；各账号的在线播放记录与续播进度彼此隔离。</p>
          <div class="lv-bar">
            <label class="lv-inline"><input type="checkbox" id="aclDefaultVisible"/><span>未配置的账号默认可见所有虚拟媒体库</span></label>
            <label class="lv-inline"><input type="checkbox" id="aclDefaultOnline"/><span>未配置的账号默认可用在线搜索/在线片源</span></label>
            <span class="grow"></span>
            <button class="lp-btn lp-btn-dark" onclick="saveAclDefaults()">保存默认策略</button>
          </div>
          <div id="aclBox" class="lv-acl-list"><div class="lv-empty">正在读取账号…</div></div>
        </div>
      </div>

      <!-- 新建媒体库弹窗 -->
      <div class="lv-modal" id="lpNewModal" hidden>
        <div class="lv-mask" onclick="lpCloseNew()"></div>
        <div class="lv-box" role="dialog" aria-modal="true" aria-label="自建媒体库">
          <div class="lv-box-h">
            <span class="t">自建媒体库</span>
            <span class="grow"></span>
            <button type="button" class="lv-x" onclick="lpCloseNew()" title="关闭">×</button>
          </div>
          <div class="lv-box-b">
            <p class="lv-desc">已有自建库可在此<strong>改名、删除、控制影视端显隐</strong>；条目建库（分类路由 / 榜单缓存）由「库列表」右上角的「同步全部」按钮触发，同步完成后条目数即时刷新。</p>
            <div class="lv-card-h">
              <span class="t">已有自建库</span>
              <span class="grow"></span>
              <button type="button" class="lp-link" onclick="loadCustomLibs()">刷新列表</button>
            </div>
            <div class="lv-list" id="customLibs"><div class="lv-empty">加载中…</div></div>
          </div>
        </div>
      </div>
    </section>

    <section class="page" id="page-sources">
      <div class="page-eyebrow">SOURCES / 片源</div>
      <h2 class="page-title">资源站</h2>
      <p class="page-desc">标准苹果 CMS 源与扩展源；启用后进入聚合搜索与海量片库。</p>

      <div class="card source-list-card">
        <div class="card-title">资源站列表 <span class="badge" id="srcCount"></span>
          <input type="text" id="srcFilter" placeholder="筛选名称/地址…" oninput="renderSources()"
                 style="margin-left:auto;max-width:168px;font-size:12px;padding:5px 9px"/>
          <button class="small" onclick="testAll()">全部测速</button>
          <button class="small" id="srcProbeBtn" onclick="sourceProbeStart()">批量探活</button>
          <button class="small ghost" id="srcProbeCancelBtn" style="display:none" onclick="sourceProbeCancel()">中止</button>
          <button class="small ghost" onclick="restoreBuiltin()">恢复内置源</button>
          <button class="small" onclick="exportCmsSources()" title="导出当前纯 CMS 源为 JSON 备份">导出</button>
          <label class="btn-sm" style="border-color:var(--accent);background:var(--accent);color:var(--bg)" title="从 JSON 文件导入 CMS 源，自动去重">
            导入<input type="file" id="cmsImportFile" accept=".json,application/json" style="display:none" onchange="importCmsFile(this)"/>
          </label>
        </div>
        <div style="overflow-x:auto">
        <table>
          <thead><tr><th style="width:42px">启用</th><th style="width:96px">选项</th><th>资源站</th>
            <th style="width:150px">连通性</th><th style="width:70px">测试</th><th style="width:44px"></th><th style="width:44px"></th></tr></thead>
          <tbody id="srcRows"><tr><td colspan="7" class="muted">加载中…</td></tr></tbody>
        </table>
        </div>
        <div id="srcProbeProgress" class="hint" style="display:none"></div>
        <div class="collapse-bar collapsed" id="srcCollapseBar" onclick="toggleSrcCollapse()">
          <span class="chev" aria-hidden="true"></span><span id="srcCollapseTxt">展开完整列表</span></div>
        <div class="row mt" style="display:grid;grid-template-columns:150px 1fr 90px auto;gap:10px" id="addGrid">
          <input type="text" id="addName" placeholder="名称（可选）"/>
          <input type="text" id="addApi" placeholder="苹果CMS JSON 接口，如 https://xxx.com/api.php/provide/vod/at/json"/>
          <label style="display:flex;align-items:center;gap:4px;font-size:12px;cursor:pointer">
            <input type="checkbox" id="addStandalone" style="width:15px;height:15px;accent-color:var(--accent)"/>独立库</label>
          <button class="primary small" style="justify-content:center" onclick="addSource()">添加</button>
        </div>
        <div class="hint">「独立库」= 该站单独生成一张媒体库卡片；「非过滤」= 不按标题/备注过滤解说/预告/花絮；
          删除内置源仅隐藏，可恢复。批量导入 TVBox 订阅请用左侧「导入订阅」。</div>
      </div>

      <div class="card src-policy-card">
        <div class="card-title">片源质量策略</div>
        <p class="card-sub">热门资源点击搜源时，按「源质量权重 → 可播直链数」排序，优先选择高质量源。</p>
        <label class="switch-row">
          <input type="checkbox" id="preferQ" checked/>
          <span>热门资源优先高质量源
            <span class="sub">关闭后只按可播直链总数选择来源</span></span>
        </label>
        <div class="btn-row"><button class="primary small" onclick="savePreferQ()">保存</button></div>
      </div>
      <div class="card src-weight-card">
        <div class="card-title">各源质量权重 <span class="badge" id="prioCount"></span>
          <button class="small" style="margin-left:auto" onclick="resetPriority()">恢复默认权重</button>
        </div>
        <p class="card-sub">数值越大越优先（-100–100，留空/0 用内省默认）。历史 Guard/csp 仅只读展示，不参与有效源策略。</p>
        <table>
          <thead><tr><th>资源站</th><th style="width:120px">质量权重</th><th>相对优先级</th></tr></thead>
          <tbody id="prioRows"><tr><td colspan="3" class="muted">加载中…</td></tr></tbody>
        </table>
        <div class="btn-row"><button class="primary small" onclick="savePriority()">保存权重</button></div>
      </div>

      <div class="card src-health-card">
        <div class="card-title">源健康画像
          <span class="hint" style="font-weight:400">按真实播放探测统计成功率/延迟，死源自动降权 15 分钟</span>
          <button class="small" style="margin-left:auto" onclick="loadHealth()">刷新</button>
        </div>
        <table>
          <thead><tr><th>源</th><th style="width:80px">样本</th>
            <th style="width:110px">成功率</th><th style="width:100px">平均延迟</th>
            <th style="width:90px">状态</th><th style="width:70px">操作</th></tr></thead>
          <tbody id="healthRows"><tr><td colspan="6" class="muted">播放几次后自动生成。</td></tr></tbody>
        </table>
      </div>
    </section>

    <!-- ============ 红果短剧（独立页：页头 + 概览卡 + 基础/播放/来源/内核更新四分区） ============ -->
    <section class="page" id="page-hongguo">
      <div class="hgx-head">
        <div class="hgx-head-l">
          <div class="hgx-eyebrow">内容 / CONTENT</div>
          <h1 class="hgx-title">红果短剧</h1>
          <p class="hgx-desc">内核状态、封面代理与媒体库映射 · 上游 base: /v/hg</p>
        </div>
        <div class="hgx-head-r">
          <button type="button" class="hgx-link" onclick="hgOpen('/ui')">打开红果网页版 ↗</button>
          <button type="button" class="hgx-btn" onclick="hgLoadStatus(true)">↻ 刷新状态</button>
        </div>
      </div>

      <div class="hgx-hero">
        <div class="hgx-hero-mark"></div>
        <div class="hgx-hero-txt">
          <div class="hgx-hero-row">
            <span class="hgx-hero-title">红果短剧</span>
            <span class="hgx-badge ok" id="hgStateBadge">内核已接管</span>
            <span class="hgx-badge q" id="hgxQualityBadge">1080P</span>
            <span class="hgx-badge n">10 秒轮询</span>
          </div>
          <div class="hgx-hero-sub">单一接管层统一提供《红果短剧》媒体库 · 上游 base: /v/hg</div>
        </div>
        <div class="hgx-hero-sw">
          <label class="hgx-sw"><input type="checkbox" id="hgEnabled" onchange="toggleHongguo(this)"/><span class="hgx-sw-track"></span></label>
          <span class="hgx-sw-label">启用</span>
        </div>
        <span id="hgHint" class="sub"></span>
      </div>

      <div class="hgx-kv hgx-kv6">
        <div class="hgx-cell"><div class="hgx-k">内核后端</div><div class="hgx-v"><span class="hg-pill off" id="hgPillBackend">后端 —</span></div></div>
        <div class="hgx-cell"><div class="hgx-k">上游</div><div class="hgx-v"><span class="hg-pill off" id="hgPillUpstream">影视 —</span></div></div>
        <div class="hgx-cell"><div class="hgx-k">延迟</div><div class="hgx-v" id="hgxLatency">—</div></div>
        <span id="hgStLatency">—</span>
      </div>

      <div class="hgx-secbar">
        <div class="hgx-secbar-l">
          <div class="hgx-sectitle">媒体库展示</div>
          <div class="hgx-secsub">基础设置 · 播放设置 · 媒体库来源</div>
        </div>
        <div class="hgx-secbar-r">
          <button type="button" class="hgx-btn" onclick="hgReloadLibrary()">重置</button>
          <button type="button" class="hgx-primary" onclick="hgSaveLibrary()">保存设置</button>
        </div>
      </div>

      <div class="hgx-grid hgx-grid3">
        <section class="hgx-card">
          <div class="hgx-card-head">
            <div>
              <div class="hgx-card-title">基础设置</div>
              <div class="hgx-card-sub">媒体库身份与内核监听</div>
            </div>
          </div>
          <div class="hgx-field">
            <div class="hgx-k">媒体库名称</div>
            <input id="hgLibTitle" maxlength="20" placeholder="红果短剧"/>
            <div class="hgx-d">飞牛影视中显示的媒体库名称；图标固定为红苹果，仅名称文字可改</div>
          </div>
          <div class="hgx-field">
            <div class="hgx-k">每页条数</div>
            <div class="hgx-num"><input id="hgPageSize" type="number" min="1" max="200" step="1" value="10"/><span>条</span></div>
            <div class="hgx-d">库内列表每页显示条数，默认 10，可改 1–200；保存后立即生效</div>
          </div>
          <div class="hgx-field">
            <div class="hgx-k">内核端口</div>
            <div class="hgx-num"><input id="hgPort" type="number" min="1" max="65535" step="1" value="8789"/></div>
            <div class="hgx-d">修改后需重启内核生效</div>
          </div>
        </section>

        <section class="hgx-card">
          <div class="hgx-card-head">
            <div>
              <div class="hgx-card-title">播放设置</div>
              <div class="hgx-card-sub">画质、封面与并发</div>
            </div>
          </div>
          <div class="hgx-field">
            <div class="hgx-k">画质偏好</div>
            <div class="hgx-seg" id="hgxSeg">
              <button type="button" data-q="1080p">1080P</button>
              <button type="button" data-q="720p">720P</button>
              <button type="button" data-q="540p">540P</button>
              <button type="button" data-q="h264">优先H.264</button>
            </div>
            <select id="hgQuality" class="hgx-native">
              <option value="1080p">1080P</option>
              <option value="720p">720P</option>
              <option value="540p">540P</option>
              <option value="h264">优先H.264</option>
            </select>
            <div class="hgx-d">优先H.264＝让内核优先给 H.264 的源（不转码）；其余按分辨率选源</div>
          </div>
          <div class="hgx-field">
            <div class="hgx-field-row">
              <div class="hgx-k">服务端转码（HEVC → H.264）</div>
              <label class="hgx-sw"><input type="checkbox" id="hgTranscode" onchange="hgSaveTranscode()"/><span class="hgx-sw-track"></span></label>
            </div>
            <div class="hgx-d">红果只给 HEVC。允许 NAS 转成 H.264 就打开；关掉＝全部直连原始流。</div>
            <div id="hgTransBody">
              <div class="hgx-field-row hgx-chkrow" style="margin-top:6px">
                <label class="hgx-chk"><input type="checkbox" id="hgTransTv" onchange="hgSaveTranscode()"/><span>电视 / 盒子</span></label>
                <label class="hgx-chk"><input type="checkbox" id="hgTransWeb" onchange="hgSaveTranscode()"/><span>网页</span></label>
                <label class="hgx-chk"><input type="checkbox" id="hgTransMobile" onchange="hgSaveTranscode()"/><span>手机</span></label>
              </div>
              <div class="hgx-d">勾哪个端，哪个端才转码；一个都不勾＝全部直连原始流。勾了＝这个端解不动 HEVC。</div>
              <div class="hgx-numgrid">
                <label class="hgx-numbox"><span>输出高度</span><input id="hgTransH" type="number" min="360" max="1080" step="120" value="720" onchange="hgSaveTranscode()"/></label>
                <label class="hgx-numbox"><span>码率 kbps</span><input id="hgTransBr" type="number" min="400" max="8000" step="100" value="1800" onchange="hgSaveTranscode()"/></label>
                <label class="hgx-numbox"><span>缓存上限 MB</span><input id="hgTransCache" type="number" min="64" max="8192" step="64" value="1024" onchange="hgSaveTranscode()"/></label>
              </div>
              <div class="hgx-d">没勾的端原样转发：不探测、不等待。解不动就把它勾上。</div>
              <div class="hgx-field-row" style="margin-top:10px">
                <div class="hgx-k" style="font-size:12px">交付方式</div>
                <div class="hgx-num" style="flex:1">
                  <select id="hgTransDelivery" onchange="hgSaveTranscode()">
                    <option value="auto">清单（推荐）</option>
                    <option value="mp4">整集 MP4（不认清单的播放器）</option>
                  </select>
                </div>
              </div>
              <div class="hgx-d">清单边转边播、起播快；整集 MP4 只给不认清单的播放器，首播要等整集转完。</div>
            </div>
            <div class="hgx-d" id="hgTransStatus">正在检测 ffmpeg…</div>
            <div id="hgDiagBox"></div>
          </div>
          <div class="hgx-field">
            <div class="hgx-k">封面代理</div>
            <div class="hgx-field-row">
              <div class="hgx-d" style="margin-top:0">经本机代理拉取封面，规避上游防盗链</div>
              <label class="hgx-sw"><input type="checkbox" id="hgCoverProxy" onchange="hgSaveCoverProxy(this)"/><span class="hgx-sw-track"></span></label>
            </div>
          </div>
          <div class="hgx-field">
            <div class="hgx-k">红果单次搜索条数</div>
            <div class="hgx-num"><input id="hgSearchLimit" type="number" min="1" max="100" step="1" value="20"/><span>条</span></div>
            <div class="hgx-d">内核一次向红果要多少条候选。拉太多会多出同名片，也更容易被上游限流；10~20 够用。它不是并发数——并发由程序按源类型自己控制（重源 8 路、普通源不限）。</div>
          </div>
        </section>

        <section class="hgx-card">
          <div class="hgx-card-head">
            <div>
              <div class="hgx-card-title">媒体库来源</div>
              <div class="hgx-card-sub">选择进入《红果短剧》库的板块</div>
            </div>
          </div>
          <div class="hgx-field">
            <div class="hgx-field-row">
              <div class="hgx-k">已选 <b id="hgSrcCount">—</b> 项</div>
              <div class="hgx-chiptools">
                <button type="button" class="hgx-mini" onclick="hgSrcAll(true)">全选</button>
                <button type="button" class="hgx-mini" onclick="hgSrcAll(false)">反选</button>
              </div>
            </div>
            <div class="hgx-chips" id="hgSources"></div>
            <div class="hgx-d">点击板块即切换显示；全选/反选为页面内即时操作，逐项同步到内核</div>
          </div>
        </section>
      </div>

      <div class="hgx-secbar">
        <div class="hgx-secbar-l">
          <div class="hgx-sectitle">内核更新</div>
          <div class="hgx-secsub">独立内核源 · 上游 hongguo-web Release，与扩展本体更新无关</div>
        </div>
        <div class="hgx-secbar-r">
          <button type="button" class="hgx-btn" id="hgUpdCheckBtn" onclick="hgUpdCheck()">检查更新</button>
          <button type="button" class="hgx-primary" id="hgUpdRunBtn" onclick="hgUpdRun(this)">一键更新</button>
        </div>
      </div>

      <section class="hgx-card hgx-card-upd">
        <div class="hgx-upd-top">
          <div class="hgx-cell"><div class="hgx-k">当前版本</div><div class="hgx-v" id="hgUpdCur">—</div></div>
        </div>
        <div class="hgx-upd-line" id="hgUpdBadgeWrap" style="display:none"><span class="hgx-badge q" id="hgUpdBadge">已是最新</span></div>
        <div class="hgx-upd-prog" id="hgUpdProg" style="display:none">
          <div class="hgx-upd-bar"><i id="hgUpdBar"></i></div>
          <div class="hgx-upd-txt" id="hgUpdProgTxt"></div>
        </div>
        <div class="hgx-upd-smoke" id="hgUpdSmoke" style="display:none"></div>
        <div class="hgx-d" id="hgUpdHint">点「检查更新」读取内核当前版本与上游 Release；更新只替换内核代码层，不动扩展本体。</div>
        <details class="hgx-upd-log" id="hgUpdLogWrap" style="display:none">
          <summary>更新日志</summary>
          <pre id="hgUpdNotes"></pre>
        </details>
      </section>
    </section>

    <!-- ============ 订阅与 JS 源（独立页） ============ -->
    <section class="page" id="page-importsub">
      <div class="page-eyebrow">SUBSCRIPTIONS / 订阅</div>
      <h2 class="page-title">订阅与 JS 源</h2>
      <div class="card sub-import-card">
        <div class="card-title">TVBox / 影视仓 / OK影视 订阅</div>
        <p class="card-sub">自动识别并分类：标准苹果CMS影视站（type 0/1）、T4 选片源
          与 <strong>远程 JS 爬虫源（DRPY）</strong>
          能直接播放的<strong>自动启用</strong>；DRPY 脚本暂未就绪的源导入后默认关闭，可稍后重试；
          Guard/普通 csp_ 等安卓依赖源仅列出识别结果、不导入；网盘/直播/无法识别的源跳过并说明原因。</p>
        <div class="row"><input type="text" id="subUrl" placeholder="配置订阅 URL（支持 base64 与多订阅聚合）" style="flex:2"/>
          <button class="primary small" onclick="importSubscription('url')">按 URL 导入</button>
        </div>
        <label class="field"><textarea id="subText" rows="7" placeholder="或直接粘贴配置 JSON（含 sites 数组）…"></textarea></label>
        <div class="btn-row">
          <label style="display:flex;align-items:center;gap:6px;font-size:13px;cursor:pointer">
            <input type="checkbox" id="subStandalone" style="width:15px;height:15px;accent-color:var(--accent)"/>
            苹果CMS源同时「作为独立媒体库」</label>
          <label style="display:flex;align-items:center;gap:5px;font-size:12px">自动刷新
            <input type="number" id="subRefreshDays" value="1" min="0" max="365" title="0=纯手动；1–365 天，连续失败 3 次暂停" style="width:58px"/> 天
          </label>
          <button class="primary small" onclick="importSubscription('text')">解析并导入</button>
        </div>
        <div id="subResult"></div>
      </div>

      <div class="card sub-drpy-card" style="margin-top:14px">
        <div class="card-title">已导入的远程 JS 爬虫（DRPY）
          <span class="pill off" id="nodePill">Node(JS)</span>
          <button class="small" id="drpyProbeBtn" onclick="drpyProbe()" style="margin-left:auto">批量探活</button>
        </div>
        <p class="card-sub">规则脚本来自订阅 URL，由本地 Node 运行时执行；脚本下载失败可重试。探活逐个用 Node 实测首页/搜索，不依赖安卓。</p>
        <div class="row" style="margin:8px 0 10px">
          <input type="text" id="drpyImportName" placeholder="源名称（留空自动读取 rule.title）" style="flex:1;min-width:180px"/>
          <label class="btn-sm primary" title="导入 drpy2 单文件 var rule = {...}，按内容哈希去重">
            导入 JS 文件<input type="file" id="drpyImportFile" accept=".js,.txt,text/javascript,text/plain" style="display:none" onchange="importDrpyFile(this)"/>
          </label>
        </div>
        <p class="hint">支持本地 drpy2 单文件规则（.js/.txt，≤2MB）；重复导入同一内容只更新，不产生重复源。脚本仅保存在本机。</p>
        <div id="drpyImportResult" class="hint"></div>
        <div id="drpyProbeBar" class="muted sm" style="display:none;margin:2px 0 8px"></div>
        <div id="drpyProbeResult" style="margin-bottom:10px"></div>
        <div id="drpyMgmt"><div class="muted sm">导入后自动显示。</div></div>
      </div>


    </section>


    <!-- ============ 播放设置 ============ -->
    <section class="page" id="page-playback">
      <div class="page-eyebrow">PLAYBACK / 播放</div>
      <h2 class="page-title">播放设置</h2>
      <p class="page-desc">仅管理播放链路：线路选择、坏线切换、分片直连与去广告；不改变订阅、源站或媒体库配置。</p>
      <div class="card play-lines-card">
        <div class="card-title">播放线路</div>
        <label class="switch-row"><input type="checkbox" id="lineFastest"/>
          <span>自动选最快线路<span class="sub">起播时并行测速、自动选首字节最快的线路；同一集短时间内固定用它</span></span></label>
        <div class="field-grid">
          <label class="field"><span>参与测速的线路数</span>
            <input type="number" id="fastestMax" min="2" max="12" style="width:100%"/></label>
          <label class="field"><span>测速超时（秒）</span>
            <input type="number" id="fastestTimeout" min="1" max="10" step="0.5" style="width:100%"/></label>
        </div>
        <label class="switch-row"><input type="checkbox" id="lineAutofail"/>
          <span>坏线自动切换<span class="sub">当前线路失效/文件不存在时自动换到可用线路，并短时跳过坏线（关闭则纯手动切线）</span></span></label>
        <label class="switch-row"><input type="checkbox" id="directPlay"/>
          <span>混合直连（视频分片不经 NAS 中转）<span class="sub">仅对验证可裸连的普通 HLS 直放线生效，播放端直连源站分片以省 NAS 带宽/负载；加密、去广告、解析线、网盘等自动回退中转。默认关闭。</span></span></label>
        <div class="btn-row"><button class="primary small" onclick="saveLines()">保存播放设置</button></div>
      </div>
      <div class="card play-adf-card">
        <div class="card-title">播放去广告（m3u8 流层）
          <label style="float:right;display:flex;align-items:center;gap:6px;font-size:12px;font-weight:400;cursor:pointer">
            <input type="checkbox" id="adfEnable" style="width:14px;height:14px;accent-color:var(--accent)" onchange="toggleAdfilter(this.checked)"/> 启用去广告</label></div>
        <div style="display:flex;align-items:center;gap:8px;margin:10px 0 2px;font-size:13px;flex-wrap:wrap">
          <span>片头跳过</span>
          <input id="adfHeadSkip" type="number" min="0" max="300" step="1" value="0"
                 style="width:78px;height:30px;padding:0 8px;border:1px solid var(--border,#ddd);border-radius:6px;background:var(--subtle,#f6f6f6);color:inherit;font-size:13px"
                 onchange="saveAdfilterHeadSkip(this.value)"/>
          <span class="muted sm">秒（0 = 关闭）</span>
          <span class="muted sm" style="flex:1 1 320px">自动规则删不掉的片头贴片广告，填广告实际长度（如 30）即可在播放时直接跳过</span>
        </div>
        <p class="card-sub">播放时实时检测当前线路并去除广告，兼容 TVBox / OK影视 Pro：<strong>① 动态检测</strong>——按分片间断边界、切片时长模式、CDN 切换、片头/片中位置实时识别广告段（无需订阅自带规则）；<strong>② 订阅 rules</strong>——导入订阅时自动收录其去广告正则，按线路域名精准剥除；<strong>③ 跨集指纹去重</strong>——同一部剧连着看几集后，自动记住反复出现在片头/片尾的广告分片地址并剥除；<strong>④ 选集过滤</strong>——剔除“关注公众号/加微信/下载APP”假选集。识别不确定或可能误伤时自动保留，不影响播放。</p>
        <div style="margin:6px 0">
          <label style="display:flex;align-items:center;gap:6px;font-size:13px;cursor:pointer">
            <input type="checkbox" id="adfDynamic" style="width:14px;height:14px;accent-color:var(--accent)" onchange="toggleAdfilterDynamic(this.checked)"/>
            播放时动态检测（识别订阅未提供规则的广告段）</label>
        </div>
        <div style="margin:6px 0;display:flex;align-items:center;gap:8px;flex-wrap:wrap">
          <label style="display:flex;align-items:center;gap:6px;font-size:13px;cursor:pointer">
            <input type="checkbox" id="adfCross" style="width:14px;height:14px;accent-color:var(--accent)" onchange="toggleAdfilterCross(this.checked)"/>
            跨集指纹去重<span class="muted sm">同一部剧多集反复出现的广告地址，看几集后自动学会</span></label>
          <button class="small" type="button" onclick="resetAdfilterCross()">清空指纹库</button>
        </div>
        <div id="adfStatus" class="muted sm" style="margin-top:6px">正在加载去广告规则…</div>
      </div>
    </section>

    <!-- ============ 搜索设置 ============ -->
    <section class="page" id="page-search">
      <div class="page-eyebrow">SEARCH / 搜索</div>
      <h2 class="page-title">搜索设置</h2>
      <div class="card search-inject-card">
        <div class="card-title">搜索注入</div>
        <p class="card-sub">支持片名拼音首字母：<code>kn</code> / <code>mz</code> / <code>mztkn</code> 可命中《名侦探柯南》等已收录片名，大小写均可。</p>
        <label class="switch-row"><input type="checkbox" id="onlineFirst"/>
          <span>在线资源结果前排展示<span class="sub">在线片库更齐全；关闭则本地优先</span></span></label>
        <label class="field" style="max-width:240px"><span>每个关键词最多注入条数（所有来源合计）</span>
          <input type="number" id="maxn" min="1" max="50" style="width:100%"/></label>
        <p class="card-sub muted">红果那种「主标题，副标题」的短剧会占掉其中好几条；想多留位置给别的来源，把它调小或关掉上面的「在线资源结果前排展示」。</p>
      </div>
      <div class="card search-filter-card">
        <div class="card-title">噪音过滤</div>
        <label class="switch-row"><input type="checkbox" id="junk"/>
          <span>按关键词过滤噪音<span class="sub">标题或备注命中噪音词则不注入</span></span></label>
        <div class="field"><span>噪音关键词 <span id="kwN" class="muted"></span>
          <span style="float:right">
            <button class="small" type="button" onclick="resetKw()">恢复默认</button>
            <button class="small" type="button" onclick="toggleKwEdit()">批量编辑</button>
          </span></span>
          <div id="kwChips" style="display:flex;flex-wrap:wrap;gap:6px;margin-bottom:8px"></div>
          <div id="kwEdit" style="display:none;margin-bottom:8px">
            <textarea id="kwArea" rows="4" placeholder="每行一个，或逗号/顿号分隔，如：解说,预告片,花絮,枪版"></textarea>
            <button class="small" type="button" onclick="applyKwText()" style="margin-top:6px">应用文本</button>
          </div>
          <div class="row"><input type="text" id="kwAdd" placeholder="添加关键词后回车" style="flex:1"/>
            <button class="small" type="button" onclick="addKw()">添加</button></div>
        </div>
        <div class="btn-row"><button class="primary small" onclick="saveCfg()">保存设置</button></div>
      </div>

    </section>

    <!-- ============ 网络与代理 ============ -->
    <section class="page" id="page-network">
      <div class="page-eyebrow">NETWORK / 网络</div>
      <h2 class="page-title">网络与代理</h2>
      <p class="page-desc">三类代理分别服务订阅下载、资源站取源和版本更新，配置彼此独立；视频分片与播放策略不因此改变。</p>
      <div class="card net-sub-card">
        <div class="card-title">订阅抓取代理（可选）
          <label style="float:right;display:flex;align-items:center;gap:6px;font-size:12px;font-weight:400;cursor:pointer">
            <input type="checkbox" id="subProxyEnable" style="width:14px;height:14px;accent-color:var(--accent)" onchange="onSubProxyToggle()"/> 启用代理</label></div>
        <p class="card-sub">仅用于<strong>拉取订阅配置与 DRPY JavaScript 规则</strong>（GitHub 等被墙/解析失败时可走 Clash）。<strong>播放、搜索、CMS 探测一律不走此代理</strong>。形如 <code>http://用户:密码@主机:端口</code>，清空=直连。</p>
        <div class="row">
          <input type="text" id="subProxyUrl" placeholder="http://Clash:密码@192.168.x.x:7890" style="flex:2" disabled/>
          <button class="small" id="subProxySaveBtn" onclick="saveSubProxy(true)" disabled>保存并测试</button>
          <button class="small" id="subProxyClearBtn" onclick="clearSubProxy()" disabled>清空(直连)</button>
        </div>
        <div id="subProxyMsg" class="muted sm" style="margin-top:6px"></div>
      </div>
      <div class="card net-src-card">
        <div class="card-title">资源站取源代理（可选 · 直连慢时）</div>
        <p class="card-sub">仅用于搜索、分类深翻、测速和播放地址解析；视频分片仍直连，不占代理带宽。留空即直连，不改变现有播放策略。</p>
        <div class="row">
          <label style="display:flex;align-items:center;gap:6px;font-size:13px;cursor:pointer">
            <input type="checkbox" id="srcProxyEnable" style="width:14px;height:14px;accent-color:var(--accent)" onchange="onSrcProxyToggle()"/> 已配置代理</label>
        </div>
        <div class="row">
          <input type="text" id="srcProxyUrl" placeholder="http://Clash:密码@192.168.x.x:7890" style="flex:2" disabled/>
          <button class="small primary" id="srcProxySaveBtn" onclick="saveSrcProxy(true)" disabled>保存并测速</button>
          <button class="small ghost danger" id="srcProxyClearBtn" onclick="clearSrcProxy()" disabled>清空</button>
        </div>
        <div class="seg" id="srcProxyMode" style="margin-top:10px" role="tablist">
          <button type="button" data-mode="auto" onclick="setSrcProxyMode('auto')">智能（推荐）</button>
          <button type="button" data-mode="on" onclick="setSrcProxyMode('on')">始终走代理</button>
          <button type="button" data-mode="off" onclick="setSrcProxyMode('off')">全部直连</button>
        </div>
        <div class="hint" id="srcProxyModeHint" style="margin-top:6px"></div>
        <div id="srcProxyMsg" class="muted sm" style="margin-top:6px"></div>
      </div>
      <div class="card net-upd-card">
        <div class="card-title">版本更新代理（可选）</div>
        <p class="card-sub">仅用于后续版本检查与下载统一安装包；仅本机保存、不随安装包分发。</p>
        <div class="row">
          <input id="updProxy" type="text" class="input" placeholder="http://用户:密码@代理IP:端口（留空直连）" style="flex:2;min-width:240px">
          <button class="small primary" id="updProxySave">保存代理</button>
        </div>
      </div>
    </section>

    <!-- ============ 数据与维护 ============ -->
    <section class="page" id="page-data">
      <div class="page-eyebrow">DATA / 维护</div>
      <h2 class="page-title">数据与维护</h2>
      <p class="page-desc">查看在线条目缓存并维护搜索、榜单、分类与健康画像数据；缓存清理不改变源站或播放配置。</p>
      <div class="card data-online-card">
        <div class="card-title">已缓存在线条目 <span class="badge" id="cacheN"></span></div>
        <div class="row"><input type="text" id="kw" placeholder="按标题过滤（在飞牛搜索过的会出现在这里）" style="flex:1"/>
          <button class="small" onclick="loadOnline()">刷新</button></div>
        <div class="longbox collapsed" id="onlineBox" style="margin-top:10px">
          <table>
            <thead><tr><th>标题</th><th style="width:100px">来源</th><th style="width:70px">集数</th></tr></thead>
            <tbody id="rows"><tr><td colspan="3" class="muted">加载中…</td></tr></tbody>
          </table>
        </div>
        <div class="collapse-bar collapsed" onclick="toggleBox('onlineBox',this)"><span class="chev" aria-hidden="true"></span><span>展开/收起</span></div>
      </div>

      <div class="card data-cache-card">
        <div class="card-title">运行缓存管理
          <span class="hint" style="font-weight:400">缓存异常或占用过大时清除，后续访问自动重建</span>
          <button class="small" style="margin-left:auto" onclick="loadCacheStatus()">刷新</button>
        </div>
        <div id="cacheGrid" class="cache-grid"><div class="muted sm">读取中…</div></div>
        <div class="btn-row">
          <button class="small danger" onclick="clearCaches(['search'])">仅清搜索缓存</button>
          <button class="small danger" onclick="clearCaches(['charts','catalog'])">清榜单+海量库</button>
          <button class="small danger" onclick="clearCaches(['search','charts','catalog'])">一键清运行缓存（不重启）</button>
          <button class="small danger" onclick="clearCaches(['health'])">重置源健康画像</button>
          <button class="small danger" onclick="clearCaches(['titles'])">清在线资源缓存（将重启）</button>
        </div>
      </div>
    </section>

    <!-- ============ 关于与更新 ============ -->
    <section class="page" id="page-about">
      <div class="page-eyebrow">ABOUT / 关于</div>
      <h2 class="page-title">关于与更新</h2>
      <p class="page-desc">版本、元数据来源与支持项目；本扩展开源免费，所有处理都在本机完成。</p>
      <div class="card about-donate-card" id="donateCard" style="text-align:center">
        <div class="card-title" style="justify-content:center">支持项目</div>
        <p class="card-sub" style="max-width:560px;margin:0 auto 12px">
          本扩展<b>开源、免费、无广告</b>，所有功能都利用业余时间开发维护。
          如果它让你的飞牛影视更好用，你的一份打赏就是对作者最大的鼓励，
          也会让后续适配新设备、维护资源解析更有动力
        </p>
        <div style="display:flex;flex-wrap:wrap;gap:20px;justify-content:center;align-items:flex-start">
          <div style="display:inline-flex;flex-direction:column;align-items:center;gap:8px">
            <div style="padding:10px;border:1px solid var(--line);border-radius:12px;background:var(--panel);display:flex;align-items:center;justify-content:center;height:260px">
              <img src="/v/ext/alipay-qr" alt="支付宝打赏码"
                   style="width:200px;height:240px;object-fit:contain;display:block;border-radius:6px"
                   onerror="this.style.display='none'"/>
            </div>
            <div class="muted sm" style="font-weight:600">支付宝扫码打赏</div>
          </div>
          <div style="display:inline-flex;flex-direction:column;align-items:center;gap:8px">
            <div style="padding:10px;border:1px solid var(--line);border-radius:12px;background:var(--panel);display:flex;align-items:center;justify-content:center;height:260px">
              <img src="/v/ext/wechat-qr" alt="微信赞赏码"
                   style="width:176px;height:240px;object-fit:contain;display:block;border-radius:6px"
                   onerror="this.style.display='none'"/>
            </div>
            <div class="muted sm" style="font-weight:600">微信扫码赞赏</div>
          </div>
        </div>
        <div class="muted sm" style="margin-top:8px">金额随意，感谢支持</div>
      </div>

      <div class="card about-intro-card">
        <div class="card-title">影视扩展 · 飞牛影视在线资源扩展</div>
        <p class="card-sub">在原生搜索 / 媒体库注入在线影视并直接调用飞牛原生播放器播放。</p>
        <div class="stack sm muted">
          <div>· 热门资源：豆瓣真实榜单四库，点击搜源、优先高质量源播放。</div>
          <div>· 海量片库：苹果 CMS 分类深翻，跨源聚合成海量四库与单源独立库。</div>
        </div>
        <div class="hint" id="aboutEdition"></div>
      </div>


      <div class="card about-tmdb-card" id="tmdbCard">
        <div class="card-title">影视元数据（豆瓣 + TMDB）</div>
        <div class="stack sm">
          <p class="card-sub">豆瓣移动公开接口提供简介 / 类型 / 评分 / 演员头像与角色（免 Key、通常更快）；TMDB 补充横幅剧照与兜底。仅识别「热门四库」与「海量四库」，单源独立/自定义等其它媒体库暂不识别。后台异步缓存，不阻塞播放。</p>
          <div style="display:flex;align-items:center;gap:14px;flex-wrap:wrap">
            <label style="display:flex;align-items:center;gap:6px"><input type="checkbox" id="tmdbEnabled"> 启用元数据富化</label>
            <label style="display:flex;align-items:center;gap:6px"><input type="checkbox" id="doubanEnabled"> 豆瓣优先（详情/演员，免 Key）</label>
          </div>
          <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center">
            <input type="text" id="tmdbKey" placeholder="TMDB API Key（32 位）" style="flex:1;min-width:220px;padding:6px 8px;border-radius:6px;border:1px solid var(--border,#d0d7de);background:var(--bg,#fff);color:inherit">
            <button class="btn primary" id="tmdbSave">保存</button>
            <button class="btn" id="tmdbTest">测试 TMDB</button>
            <button class="btn" id="doubanTest">测试豆瓣</button>
          </div>
          <div class="hint" id="tmdbStatus">API Key 仅存本机，不入包、不上传。可在 themoviedb.org/settings/api 免费申请。</div>
        </div>
      </div>

      <div class="card">
        <div class="card-title">免责声明与版权声明</div>
        <div class="stack sm muted" style="line-height:1.7">
          <div><b>1. 工具性质：</b>本扩展是<b>开源、免费</b>的技术研究与个人媒体库整理工具，仅在你自己的 NAS / 设备上本地运行。它是一个中立的“播放器 / 接口聚合”技术框架，本身<b>不提供、不存储、不上传、不分发、不转码</b>任何影视、图片、字幕、播放地址或资源站点信息，也<b>不内置任何资源数据库、订阅、站点地址或第三方执行脚本</b>。</div>
          <div><b>2. 源由你选择：</b>所有在线内容均来自你<b>自行添加或主动部署</b>的第三方接口、TVBox 订阅、DRPY JavaScript 规则或红果容器；内置红果仅提供部署入口，点击后才会下载镜像并启用。是否添加、添加什么、是否启用，完全由你决定并自行承担。Guard/普通 csp_ 等安卓执行源不受支持。请仅使用你拥有合法授权或有权访问的内容与组件。</div>
          <div><b>3. 版权归原权利人：</b>第三方接口返回内容的版权归原权利人所有。本项目不依附、不代表任何内容提供方，不对任何第三方内容的合法性、准确性、可用性负责；如涉及版权问题，请联系内容实际提供方处理。</div>
          <div><b>4. 仅供学习交流：</b>本工具仅供学习、研究与个人合法播放自有或已获授权内容使用，<b>不得用于商业用途，不得下载、录制、再传播任何侵权内容</b>。请遵守你所在地的法律法规。</div>
          <div><b>5. 风险与责任：</b>第三方接口可能失效、变更或包含不当内容；使用过程中产生的流量、账号、费用与一切法律责任均由<b>使用者本人</b>承担，与本工具作者无关。请合法、自律使用，并妥善管理设备与访问权限，避免 18 周岁以下人员接触不适宜内容。</div>
          <div><b>6. 侵权处理：</b>如任何权利人认为本工具的某项技术实现涉及其合法权益，可通过项目仓库 Issue 联系作者，核实后将及时处理。</div>
        </div>
      </div>
    </section>
    </div>
  </main>
</div>

<div class="more-menu" id="moreNav"></div>
<nav class="bottom-nav" id="bottomNav" aria-label="移动端管理导航"></nav>

<div id="toast"></div>

<!-- 资源站编辑弹窗 -->
<div class="modal-mask" id="srcEditMask" onclick="if(event.target===this)closeSrcEdit()">
  <div class="modal">
    <h3>编辑资源站</h3>
    <input type="hidden" id="seId"/>
    <label class="fld">显示名称</label>
    <input type="text" id="seName" maxlength="40" placeholder="给这个资源站起个名字"/>
    <label class="fld">订阅 / 接口地址（苹果CMS JSON）</label>
    <input type="text" id="seApi" placeholder="https://xxx.com/api.php/provide/vod/at/json"/>
    <div class="hint" id="seHint" style="margin-top:8px"></div>
    <div class="modal-foot">
      <button class="small" onclick="closeSrcEdit()">取消</button>
      <button class="primary small" onclick="saveSrcEdit()">保存</button>
    </div>
  </div>
</div>

<script>
/* 导航唯一配置源：侧栏 / 底部五入口 / 更多面板 三处均由本表渲染 */
(function(){
  var ICON={
    overview:'<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/>',
    library:'<rect x="4" y="5" width="16" height="14" rx="1"/><path d="M8 5v14M16 5v14M4 9h4M4 15h4M16 9h4M16 15h4"/>',
    sources:'<path d="M4 18a8 8 0 0 1 16 0M7 18a5 5 0 0 1 10 0M10 18a2 2 0 0 1 4 0M12 18v3"/>',
    hongguo:'<rect x="2" y="5" width="14" height="14" rx="2"/><path d="M16 10l6-3v10l-6-3z"/><path d="M6 9h4"/>',
    importsub:'<path d="M12 3v12M7 10l5 5 5-5M5 21h14"/>',
    playback:'<rect x="3" y="4" width="18" height="14" rx="2"/><path d="m10 9 5 3-5 3zM8 22h8"/>',
    search:'<circle cx="11" cy="11" r="7"/><path d="m20 20-4-4"/>',
    network:'<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3a15 15 0 0 1 0 18M12 3a15 15 0 0 0 0 18"/>',
    data:'<ellipse cx="12" cy="5" rx="8" ry="3"/><path d="M4 5v7c0 1.7 3.6 3 8 3s8-1.3 8-3V5M4 12v7c0 1.7 3.6 3 8 3s8-1.3 8-3v-7"/>',
    about:'<circle cx="12" cy="12" r="9"/><path d="M12 11v6M12 7h.01"/>',
    more:'<circle cx="5" cy="12" r="1.6"/><circle cx="12" cy="12" r="1.6"/><circle cx="19" cy="12" r="1.6"/>'
  };
  /* page: 页面 key；label: 显示名；group: 侧栏分组；mobile: 是否进底部五入口 */
  var NAV=[
    {page:"overview", label:"概览",         group:"总览",     mobile:true},
    {page:"library",  label:"媒体库",       group:"内容",     mobile:true},
    {page:"sources",  label:"资源站",       group:"片源",     mobile:true},
    {page:"hongguo",  label:"红果短剧",     group:"片源",     mobile:false},
    {page:"importsub",label:"订阅与 JS 源", group:"片源",     mobile:false},
    {page:"playback", label:"播放设置",     group:"播放与搜索",mobile:true},
    {page:"search",   label:"搜索设置",     group:"播放与搜索",mobile:false},
    {page:"network",  label:"网络与代理",   group:"系统",     mobile:false},
    {page:"data",     label:"数据与维护",   group:"系统",     mobile:false},
    {page:"about",    label:"关于与更新",   group:"系统",     mobile:false}
  ];
  function svg(page){
    return '<svg class="icon" viewBox="0 0 24 24" aria-hidden="true">'+(ICON[page]||"")+'</svg>';
  }
  function item(entry){
    var b=document.createElement("button");
    b.type="button";
    b.className="nav-item"+(entry.page==="overview"?" active":"");
    b.setAttribute("data-page",entry.page);
    b.innerHTML=svg(entry.page)+"<span>"+entry.label+"</span>";
    return b;
  }
  /* 侧栏：按分组输出，分组顺序取配置出现顺序 */
  var nav=document.getElementById("nav");
  if(nav){
    nav.innerHTML="";
    var seen={};
    NAV.forEach(function(entry){
      if(!seen[entry.group]){
        seen[entry.group]=1;
        var g=document.createElement("div");
        g.className="nav-group-label";
        g.textContent=entry.group;
        nav.appendChild(g);
      }
      nav.appendChild(item(entry));
    });
  }
  /* 手机底部五入口：前四页 + 更多 */
  var bottom=document.getElementById("bottomNav");
  if(bottom){
    bottom.innerHTML="";
    NAV.filter(function(e){return e.mobile;}).forEach(function(e){bottom.appendChild(item(e));});
    var moreBtn=document.createElement("button");
    moreBtn.type="button";
    moreBtn.className="nav-item";
    moreBtn.id="moreNavBtn";
    moreBtn.setAttribute("aria-expanded","false");
    moreBtn.setAttribute("aria-controls","moreNav");
    moreBtn.innerHTML=svg("more")+"<span>更多</span>";
    moreBtn.addEventListener("click",function(){
      if(typeof window.toggleMoreNav==="function"){window.toggleMoreNav();}
    });
    bottom.appendChild(moreBtn);
  }
  /* 更多面板：未进底栏的页面 */
  var more=document.getElementById("moreNav");
  if(more){
    more.innerHTML="";
    NAV.filter(function(e){return !e.mobile;}).forEach(function(e){
      var b=item(e);
      b.className="nav-item";
      b.addEventListener("click",function(){
        more.classList.remove("show");
        var mb=document.getElementById("moreNavBtn");
        if(mb){mb.setAttribute("aria-expanded","false");}
      });
      more.appendChild(b);
    });
  }
})();
</script>
<script>
const $=(id)=>document.getElementById(id);
const $$=(sel)=>Array.from(document.querySelectorAll(sel));
const ICON_PATHS={
  movie:'<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M7 5v14M17 5v14M3 9h4M3 15h4M17 9h4M17 15h4M10 10l5 2-5 2z"/>',
  tv:'<rect x="3" y="5" width="18" height="13" rx="2"/><path d="m9 2 3 3 3-3M8 22h8"/>',
  anime:'<rect x="4" y="4" width="16" height="16" rx="4"/><path d="M8 10h.01M16 10h.01M8 15c2 2 6 2 8 0"/>',
  variety:'<rect x="9" y="3" width="6" height="12" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3M8 21h8"/>',
  globe:'<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3a15 15 0 0 1 0 18M12 3a15 15 0 0 0 0 18"/>',
  source:'<path d="M4 18a8 8 0 0 1 16 0M7 18a5 5 0 0 1 10 0M10 18a2 2 0 0 1 4 0M12 18v3"/>',
  puzzle:'<path d="M8 3h3v3a2 2 0 1 0 4 0V3h3a2 2 0 0 1 2 2v4h-3a2 2 0 1 0 0 4h3v4a2 2 0 0 1-2 2h-4v-3a2 2 0 1 0-4 0v3H6a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h2z"/>',
  cloud:'<path d="M7 18a4 4 0 1 1 1-7.9A6 6 0 0 1 19 8a5 5 0 0 1 0 10H7z"/>',
  chart:'<path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/>',
  folder:'<path d="M3 6a2 2 0 0 1 2-2h5l2 3h7a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
  edit:'<path d="M12 20h9M16.5 3.5a2 2 0 0 1 3 3L8 18l-4 1 1-4z"/>',
  trash:'<path d="M4 7h16M9 7V4h6v3M7 7l1 14h8l1-14M10 11v6M14 11v6"/>'
};
function icon(name){return `<svg class="icon" viewBox="0 0 24 24" aria-hidden="true">${ICON_PATHS[name]||ICON_PATHS.folder}</svg>`;}
let CFG=null,KWS=[],STATUS=null,PRIO={};
const FEAT_DDUO=false,FEAT_ADULT=true;

function toast(m,kind){const t=$("toast");t.textContent=m;t.className="show "+(kind==="fail"?"fail":"ok");
  clearTimeout(window._tt);window._tt=setTimeout(()=>t.className="",2200);}
function esc(s){return String(s==null?"":s).replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));}
/* 后端不可用时必须显式喊出来：以前 fetch 失败只会抛在某个 await 里，页面
   表现成整屏「读取中/—」，看起来像「后台挂了」，实际是某个接口失败或应用
   没启动。这里统一记一次，并在顶部弹一条红色横幅。 */
function backendDown(p,e){
  try{
    let b=document.getElementById("beDown");
    if(!b){b=document.createElement("div");b.id="beDown";
      b.style.cssText="position:fixed;left:0;right:0;top:0;z-index:9999;background:#c0392b;color:#fff;font:13px/1.6 system-ui,sans-serif;padding:8px 14px;white-space:pre-wrap";
      (document.body||document.documentElement).appendChild(b);}
    const why=(e&&e.name==="TypeError")?"应用没有响应（进程未启动/已崩溃，或端口不通）":String((e&&e.message)||e||"");
    b.textContent="后台接口失败："+p+"　原因："+why;
  }catch(_){}
}
async function jget(p){let r;try{r=await fetch(p);}catch(e){backendDown(p,e);throw e;}
  if(!r.ok){backendDown(p,new Error("HTTP "+r.status));throw new Error(p+" "+r.status);}return r.json();}
async function jpost(p,b){let r;try{r=await fetch(p,{method:"POST",headers:{"Content-Type":"application/json"},
  body:JSON.stringify(b||{})});}catch(e){backendDown(p,e);throw e;}
  if(!r.ok){backendDown(p,new Error("HTTP "+r.status));throw new Error(p+" "+r.status);}
  return r.json();}
async function toggleTakeover(el){
  if(el.checked)return;
  if(!confirm("确定关闭插件接管吗？\n\n关闭后管理页将不可用，飞牛影视会恢复官方接口。如需恢复，请在飞牛应用中心重新启动插件。")){
    el.checked=true;return;
  }
  el.disabled=true;
  try{
    const rr=await fetch("/v/api/ext/takeover/disable",{method:"POST",
      headers:{"Content-Type":"application/json","x-fnmedia-admin":"1"},
      body:JSON.stringify({confirm:true})});
    const r=await rr.json();
    if(!rr.ok||!r.ok)throw new Error(r.msg||("HTTP "+rr.status));
    $("takeoverHint").textContent="正在关闭接管并恢复官方接口，管理页即将不可用…";
    toast("关闭请求已受理");
  }catch(e){
    el.checked=true;el.disabled=false;
    alert("关闭接管失败："+e.message);
  }
}

/* ---------- 红果短剧：独立页（接管设置，界面参照社区 hongguo-ext 后台） ---------- */
/* 网页版本身是内核整页（与社区 hongguo-ext 同一套界面），经 /v/hg/ 透明代理提供；
   状态、参数与自测走接管层扩展接口 /v/api/ext/hongguo/*。 */
const HG_SOURCES=[
  ["热门推荐","/ui?board=recommend"],
  ["热播榜","/ui?board=hot"],
  ["新剧榜","/ui?board=new"],
  ["短剧","/ui?genre=short_play"],
  ["漫剧","/ui?genre=comic_series"],
  ["AI短剧","/ui?genre=ai_series"]
];
function hgMsg(text,ok){
  if(typeof toast==="function"){if(ok===false)toast(text,"fail");else toast(text);return;}
  console.log(text);
}
function hgBasePath(){
  // 服务端前缀固定为 /v/hg（app.py HG_UI_PREFIX），必须用绝对路径。
  // 早前按 location.pathname 推导：管理台在 /v/online-admin，会被算成 /v/v/hg，
  // 命中管理台自身 SPA（/v/assets/*），打开的不是红果网页版。
  return "/v/hg";
}
// 写进 localStorage 的 API 基址必须是绝对地址：hg_api 与 origin 共享，
// 相对路径会随页面目录变化，直连网页版时前缀串用，把 HTML 当 JSON 解析而崩溃。
function hgApiBase(){
  try{return location.origin+hgBasePath();}catch(e){return hgBasePath();}
}
function hgOpen(path){
  const base=hgBasePath();
  try{localStorage.setItem("hg_api",hgApiBase());}catch(e){}
  window.open(base+(path||"/ui"),"_blank","noopener");
}
async function hgLoadStatus(manual){
  const badge=$("hgStateBadge");
  const pill=(id,ok,label)=>{const el=$(id);if(!el)return;el.className="hg-pill "+(ok?"on":"off");el.textContent=label+(ok?"正常":"异常");};
  try{
    const r=await fetch("/v/api/ext/hongguo/status",{cache:"no-store"});
    const j=await r.json();
    const d=(j&&j.data)||{};
    const on=!!d.enabled, reach=!!d.reachable, up=!!d.upstream_ok;
    if(badge){
      badge.textContent=!on?"已停止接管":(reach?"内核在线":"内核离线");
      badge.className="hg-tag"+((on&&reach)?" on":" off");
      badge.title=reach?("响应 "+d.latency_ms+" ms"):"内核不可达，请检查应用状态与端口";
    }
    if($("hgStTakeover"))$("hgStTakeover").textContent=d.takeover_socket||"—";
    if($("hgStReal"))$("hgStReal").textContent=d.real_socket||"—";
    if($("hgStBase"))$("hgStBase").textContent=d.backend_base||d.base_url||"—";
    pill("hgPillBackend",reach,"后端 ");
    pill("hgPillUpstream",up,"影视 ");
    if($("hgStLatency"))$("hgStLatency").textContent=
      (on?(reach?("内核健康检查 "+d.latency_ms+" ms"):"内核健康检查失败"):"红果已停止接管")+" · 虚拟库 "+(d.library&&d.library.title||"—");
    hgFillLibrary(d);
    if(manual)hgMsg("状态已刷新");
  }catch(e){
    if(badge){badge.textContent="状态获取失败";badge.className="hg-tag off";}
    pill("hgPillBackend",false,"后端 ");
    pill("hgPillUpstream",false,"影视 ");
    if(manual)hgMsg("状态获取失败",false);
  }
}
function hgFillLibrary(d){
  const put=(id,v)=>{const el=$(id);if(el&&v!==undefined&&v!==null&&v!=="")el.value=v;};
  // 标题固定带 🍎 前缀，输入框只回填名称文字部分，避免用户误删图标
  const _full=(d.library&&d.library.title)||"";
  const _name=_full.replace(/^[\u{1F000}-\u{1FAFF}\u{2600}-\u{27BF}\u{2B00}-\u{2BFF}\uFE0F\s]+/u,"");
  put("hgLibTitle",_name);
  put("hgSearchLimit",d.search_limit);
  if($("hgPageSize"))$("hgPageSize").value=(d.page_size!=null?d.page_size:10);
  put("hgPort",d.port);
  if($("hgQuality")&&d.quality)$("hgQuality").value=d.quality;
  if($("hgCoverProxy")&&d.cover_proxy!==undefined&&d.cover_proxy!==null)$("hgCoverProxy").checked=!!d.cover_proxy;
  if($("hgTranscode"))hgLoadTranscode();
}
function hgTransGroups(){
  const out=[];
  if($("hgTransTv")&&$("hgTransTv").checked)out.push("tv");
  if($("hgTransWeb")&&$("hgTransWeb").checked)out.push("web");
  if($("hgTransMobile")&&$("hgTransMobile").checked)out.push("mobile");
  return out;
}
/* 总开关关掉 → 下面整块压暗不可点：关了就是全直连，勾选和数值都不生效 */
function hgTranscodeDim(on){
  const box=$("hgTransBody");
  if(box)box.classList.toggle("hgx-off",!on);
  const ids=["hgTransTv","hgTransWeb","hgTransMobile","hgTransH","hgTransBr",
             "hgTransCache","hgTransDelivery"];
  ids.forEach(function(id){const el=$(id);if(el)el.disabled=!on;});
}
async function hgSaveTranscode(){
  const num=(id,def)=>{const el=$(id);const v=el?parseInt(el.value,10):NaN;return isFinite(v)?v:def;};
  const on=!!($("hgTranscode")&&$("hgTranscode").checked);
  hgTranscodeDim(on);
  if(!on){
    /* 关掉总开关不需要「至少勾一个端」：这一刻它本来就不转，直接存总开关 */
    try{
      const body={hongguo_transcode:false};
      const r=await jpost("/v/api/ext/config",body);
      if(r&&r.code===0){if(CFG)Object.assign(CFG,body);toast("已关闭：全部直连原始流");hgLoadTranscode();}
      else toast(r.msg||"保存失败","fail");
    }catch(e){toast(String(e),"fail");}
    return;
  }
  const body={
    hongguo_transcode: true,
    hongguo_transcode_clients: hgTransGroups(),
    hongguo_transcode_height: num("hgTransH",720),
    hongguo_transcode_bitrate: num("hgTransBr",1800),
    hongguo_transcode_cache_mb: num("hgTransCache",1024),
    hongguo_tv_delivery: ($("hgTransDelivery")?$("hgTransDelivery").value:"auto")
  };
  try{
    const r=await jpost("/v/api/ext/config",body);
    if(r&&r.code===0){
      if(CFG)Object.assign(CFG,body);
      toast("转码设置已保存");hgLoadTranscode();
    }else toast(r.msg||"保存失败","fail");
  }catch(e){toast(String(e),"fail");}
}
function hgKindGroup(kind){
  /* 最近一次请求识别出的端 → 对应的那个勾。手机(kind=android/ios)合成一类。 */
  if(kind==="tv")return "hgTransTv";
  if(kind==="web")return "hgTransWeb";
  if(kind==="android"||kind==="ios")return "hgTransMobile";
  return "";
}
async function hgMarkKind(kind){
  /* 一键「这个端解不动」：勾上它那一类并保存。只有三个勾能表达转码范围，
     所以这里也只能按类勾，不按 IP 点名。 */
  const id=hgKindGroup(kind);
  if(!id){toast("识别不出这台属于哪一类，去上面的勾里手动选","fail");return;}
  const el=$(id);
  if(!el)return;
  if(!el.checked){el.checked=true;}
  const sw=$("hgTranscode");
  if(sw&&!sw.checked){sw.checked=true;}
  await hgSaveTranscode();
}
async function hgDiagEpisode(){
  /* 真跑 20 秒转码，把「为什么只出 2 秒」用事实答出来：哪一档、几片、多少秒、退出码、日志。 */
  const box=$("hgDiagBox");
  if(box)box.innerHTML='<div style="margin-top:6px;font-size:11px">正在跑 20 秒诊断转码…</div>';
  try{
    const r=await jget("/v/api/ext/hongguo/transcode/diag");
    if(!r||r.code!==0){window.__hgDiagHtml='<div style="margin-top:6px;color:var(--warn,#c80);font-size:11px">诊断失败：'+esc((r&&r.msg)||"未知原因")+'</div>';if(box)box.innerHTML=window.__hgDiagHtml;return;}
    const d=r.data||{};
    const rows=[
      ["转码档位", d.accel||"—"],
      ["产出分片", (d.segments||0)+" 片"],
      ["产出时长", (d.seconds||0)+" 秒"],
      ["退出码", (d.rc===null||d.rc===undefined)?"仍在跑":String(d.rc)],
      ["硬件能力", "vaapi="+(d.probe&&d.probe.vaapi?"有":"无")+" · qsv="+(d.probe&&d.probe.qsv?"有":"无")+" · "+(d.probe&&d.probe.encoder||"")]
    ];
    let html='<div style="margin-top:8px;padding:8px 10px;border-radius:8px;background:var(--raised);font-family:ui-monospace,monospace;font-size:11px;line-height:1.7">';
    rows.forEach(function(kv){html+=esc(kv[0])+'：<b>'+esc(kv[1])+'</b><br>';});
    if(d.log)html+='<div style="margin-top:6px;color:var(--muted-fg,#8a8f98);white-space:pre-wrap">'+esc(d.log)+'</div>';
    html+='<div style="margin-top:6px;color:var(--muted-fg,#8a8f98)">'+esc(d.cmd||"")+'</div></div>';
    window.__hgDiagHtml=html;
  }catch(e){
    window.__hgDiagHtml='<div style="margin-top:6px;color:var(--warn,#c80);font-size:11px">诊断请求失败：'+esc(String(e))+'</div>';
  }
  if(box)box.innerHTML=window.__hgDiagHtml;
}
async function hgLoadTranscode(){
  const st=$("hgTransStatus");
  try{
    const r=await jget("/v/api/ext/hongguo/transcode/status");
    const d=(r&&r.data)||{},p=d.probe||{};
    if($("hgTranscode"))$("hgTranscode").checked=d.enabled!==false;
    hgTranscodeDim(d.enabled!==false);
    const gs=d.groups||[];
    if($("hgTransTv"))$("hgTransTv").checked=gs.indexOf("tv")>=0;
    if($("hgTransWeb"))$("hgTransWeb").checked=gs.indexOf("web")>=0;
    if($("hgTransMobile"))$("hgTransMobile").checked=gs.indexOf("mobile")>=0;
    if($("hgTransH")&&d.height)$("hgTransH").value=d.height;
    if($("hgTransBr")&&d.bitrate)$("hgTransBr").value=d.bitrate;
    if($("hgTransCache")&&d.cache_limit_mb)$("hgTransCache").value=d.cache_limit_mb;
    if($("hgTransDelivery")&&d.delivery){
      /* 老配置里可能存着 hls（早期"边转边播"档），现在它就是推荐档「清单」 */
      $("hgTransDelivery").value=(d.delivery==="mp4")?"mp4":"auto";
    }
    if(!st)return;
    const enc=(p.encoder||"").toLowerCase();
    const encLabel=enc.indexOf("vaapi")>=0?'VA-API 硬件转码'
      :(enc.indexOf("qsv")>=0?'QSV 硬件转码':'CPU 软转（libx264）');
    if(!p.ready){
      st.innerHTML='<span style="color:var(--warn,#c80)">● 不可用</span>　'+esc(p.note||"未找到 ffmpeg");
    }else{
      st.innerHTML='<span style="color:var(--ok,#3a9)">● 可用</span>　'+esc(encLabel)
        +'　运行中 <b>'+(d.active||0)+'</b> 路'
        +'　切片占用 '+(d.cache_used_mb||0)+' / '+(d.cache_limit_mb||1024)+' MB'
        +(p.note?('　'+esc(p.note)):'');
    }
    const lf=d.last_failure||{};
    if(lf&&lf.err){
      st.innerHTML+='<div style="margin-top:6px;color:var(--warn,#c80);white-space:pre-wrap;font-family:ui-monospace,monospace;font-size:11px">最近转码失败：'+esc(lf.err)+'</div>';
    }
    if(window.__hgDiagHtml&&$("hgDiagBox")){$("hgDiagBox").innerHTML=window.__hgDiagHtml;}
    const sg=d.seg_stats||{};
    if(sg&&((sg.miss||0)>0||(sg.fallback||0)>0||(sg.bad||0)>0)){
      st.innerHTML+='<div style="margin-top:6px;color:var(--muted-fg,#8a8f98);font-family:ui-monospace,monospace;font-size:11px">转码分片：命中 '+esc(sg.ok||0)+'　缺失 '+esc(sg.miss||0)+'　补尾 '+esc(sg.fallback||0)+((sg.ok||sg.miss||sg.bad)?'':'　（还没有分片请求）')+'</div>';
      if((sg.fallback||0)>0){
        st.innerHTML+='<div style="margin-top:4px;color:var(--warn,#c80);font-size:11px">补尾 '+esc(sg.fallback)+' 次：这几片没等到转出来，用上一片顶住了，画面会顿一下。转码跟不上时把输出高度降到 540。</div>';
      }
    }
    const dr=d.direct||{};
    if(dr&&dr.n&&(dr.status===0||dr.status>=400)){
      const dk={tv:"TV",web:"网页",android:"安卓",ios:"iOS",unknown:"未识别"}[dr.kind]||dr.kind||"?";
      st.innerHTML+='<div style="margin-top:6px;color:var(--warn,#c80);font-family:ui-monospace,monospace;font-size:11px">直连取流出错：'+esc(dk)+'　HTTP '+esc(dr.status||"-")+'　'+esc(dr.ctype||"无类型")+(dr.note?('　'+esc(dr.note)):'')+'</div>';
    }
    const cd=d.codec||{};
    if(cd&&cd.codec){
      const dfmt=(cd.codec||"")+" "+(cd.profile||"")+" "+(cd.pix_fmt||"");
      const ten=String(cd.pix_fmt||"").includes("10");
      st.innerHTML+='<div style="margin-top:6px;color:var(--muted-fg,#8a8f98);font-family:ui-monospace,monospace;font-size:11px">源流编码：'+esc(dfmt.trim())+(cd.key?('　（'+esc(cd.key)+'）'):'')+(ten?'<br><span style="color:var(--warn,#c80)">10bit 片源：部分手机硬解不了；勾「手机」让 NAS 转 8bit H.264 即可。</span>':'')+'</div>';
    }
    const lm=d.last_media||{};
    if(lm&&lm.kind&&(d.groups||[]).indexOf("tv")>=0&&lm.kind!=="tv"){
      /* 只在「勾了电视、却按别的端走了」这种矛盾里出现一行，平时不占地方 */
      const lk={tv:"TV",web:"网页",android:"安卓",ios:"iOS",unknown:"未识别"}[lm.kind]||lm.kind;
      const stage=(lm.stage==="payload")?"下发地址":"取流";
      const ua=String(lm.ua||"").slice(0,58);
      st.innerHTML+='<div style="margin-top:6px;color:var(--warn,#c80);font-size:11px">上次'+stage+'：识别为 '+esc(lk)+'　→ 按直发走了'+(ua?('　UA '+esc(ua)):'')+'</div>';
    }
    const mps=d.mp4_sessions||[];
    if(mps.length){
      const done=mps.filter(function(x){return x.done}).length;
      const run=mps.filter(function(x){return x.running}).length;
      st.innerHTML+='<div style="margin-top:6px;color:var(--muted-fg,#8a8f98);font-family:ui-monospace,monospace;font-size:11px">整集 MP4：就绪 '+done+' 份'+(run?('　转码中 '+run+' 份'):'')+'（共 '+mps.length+' 份，转完一次就缓存，再看同一集不用等）</div>';
    }
  }catch(e){
    if(st)st.textContent="转码状态读取失败："+String(e);
  }
}
async function hgSaveLibrary(){
  const num=(id,def)=>{const el=$(id);const v=el?parseInt(el.value,10):NaN;return isFinite(v)?v:def;};
  const body={
    hongguo_library_title:($("hgLibTitle")?$("hgLibTitle").value:"").trim(),
    hongguo_search_limit:num("hgSearchLimit",20),
    hongguo_page_size:num("hgPageSize",10),
    hongguo_port:num("hgPort",8788),
    hongguo_quality:$("hgQuality")?$("hgQuality").value:"1080p",
  };
  const portOld=(CFG&&CFG.hongguo_port!=null)?parseInt(CFG.hongguo_port,10):null;
  try{
    const r=await jpost("/v/api/ext/config",body);
    if(r&&r.code===0){
      if(CFG){
        CFG.hongguo_library_title=body.hongguo_library_title;
        CFG.hongguo_search_limit=body.hongguo_search_limit;
        CFG.hongguo_page_size=body.hongguo_page_size;
        CFG.hongguo_port=body.hongguo_port;
        CFG.hongguo_quality=body.hongguo_quality;
      }
      hgMsg((portOld!==null&&portOld!==body.hongguo_port)?"已保存，端口变更需重启应用后生效":"展示设置已保存");
      hgLoadStatus(false);
    }else{
      hgMsg("保存失败"+(r&&r.msg?"："+r.msg:""),false);
    }
  }catch(e){hgMsg("保存失败",false);}
}
async function hgSaveCoverProxy(el){
  const on=!!el.checked;el.disabled=true;
  try{
    const r=await jpost("/v/api/ext/config",{hongguo_cover_proxy:on});
    if(r&&r.code===0){if(CFG)CFG.hongguo_cover_proxy=on;hgMsg(on?"封面代理已开启":"封面代理已关闭");}
    else{el.checked=!on;hgMsg("保存失败",false);}
  }catch(e){el.checked=!on;hgMsg("保存失败",false);}
  finally{el.disabled=false;}
}
function renderHongguo(){
  const on=CFG?CFG.hongguo_enabled!==false:true;
  const el=$("hgEnabled");if(el)el.checked=on;
  const cp=$("hgCoverProxy");
  if(cp&&CFG&&CFG.hongguo_cover_proxy!==undefined&&CFG.hongguo_cover_proxy!==null)cp.checked=!!CFG.hongguo_cover_proxy;
  const h=$("hgHint");
  if(h)h.textContent=on?"已开启：红果短剧参与飞牛影视的聚合搜索、榜单与在线片源注入。"
    :"已关闭：红果短剧不参与搜索与片源注入，其它资源站照常使用。";
  if(typeof window.hgLoadSrc==="function")window.hgLoadSrc();else if(typeof buildChips==="function")buildChips();
  hgLoadStatus(false);
}
async function toggleHongguo(el){
  const on=!!el.checked;el.disabled=true;
  try{
    const r=await jpost("/v/api/ext/config",{hongguo_enabled:on});
    if(r&&r.code===0){
      if(CFG)CFG.hongguo_enabled=on;
      renderHongguo();
      hgMsg(on?"红果短剧已启用":"红果短剧已关闭");
    }else{
      el.checked=!on;renderHongguo();hgMsg("保存失败",false);
    }
  }catch(e){
    el.checked=!on;renderHongguo();hgMsg("保存失败",false);
  }finally{el.disabled=false;}
}

/* ---------- 红果页改版：来源计数 / 全选反选 / 重置 / 内核更新 ---------- */
function hgSrcCount(){
  const box=$("hgSources");
  const btns=box?box.querySelectorAll("[data-hgsrc]"):[];
  const all=btns.length;
  let on=0;
  for(let i=0;i<all;i++){if(btns[i].classList.contains("on"))on++;}
  const el=$("hgSrcCount");
  if(el)el.textContent=all?(on+" / "+all):"—";
  return {all:all,on:on};
}
let hgSrcBusy=false;
async function hgSrcAll(mode){
  const box=$("hgSources");
  if(!box)return;
  if(!box.querySelector("[data-hgsrc]")){hgMsg("来源尚未加载完成，请稍后重试",false);return;}
  if(typeof window.hgSrcApply!=="function"){hgMsg("来源组件未就绪，请刷新后重试",false);return;}
  if(hgSrcBusy){hgMsg("正在同步来源设置，请稍候",false);return;}
  hgSrcBusy=true;
  /* 纯前端交互：先即时切换全部选中态，再串行同步 /v/api/ext/hongguo/sources */
  let r=null;
  try{ r=await window.hgSrcApply(!!mode); }finally{ hgSrcBusy=false; }
  hgSrcCount();
  if(!r||!r.ok){hgMsg("来源尚未加载完成，请稍后重试",false);return;}
  hgMsg(r.total?((mode?"已全选 ":"已反选 ")+r.total+" 项"):(mode?"来源已全部选中":"来源已全部隐藏"));
}
function hgReloadLibrary(){
  hgLoadStatus(false);
  hgSrcCount();
  hgMsg("已按当前生效配置重新载入");
  hgUpdInit(true);
}
function hgSyncQualityBadge(){
  const q=$("hgQuality"),b=$("hgxQualityBadge");
  if(b&&q&&q.value)b.textContent=(q.value==="h264")?"H.264":String(q.value).toUpperCase();
}
/* 内核更新：独立接口 /v/api/ext/hongguo/kernel/update/check|status|now（上游 hongguo-web） */
let HG_UPD_TIMER=null,HG_UPD_READY=false;
function hgUpdShow(id,on){const el=$(id);if(el)el.style.display=on?"":"none";}
function hgUpdPct(v){
  const cl=function(x){return Math.max(0,Math.min(100,Number(x)||0));};
  if(typeof v==="number"&&isFinite(v))return cl(v);
  if(v&&typeof v==="object"){
    let p=v.percent;
    if(p===undefined||p===null)p=v.pct;
    if(p===undefined||p===null)p=v.progress;
    if((p===undefined||p===null)&&Number(v.total||v.size||0)>0){
      p=Number(v.current||v.done||0)/Number(v.total||v.size)*100;
    }
    if(p!==undefined&&p!==null)return cl(p);
    return 0;
  }
  const m=/([0-9]+(?:\.[0-9]+)?)\s*%/.exec(String(v||""));
  return m?cl(parseFloat(m[1])):0;
}
function hgUpdProgLabel(v,pct){
  if(v&&typeof v==="object"){
    const ph=String(v.phase||v.stage||v.label||"处理中");
    return ph+" "+pct+"%";
  }
  const s=String(v||"").trim()||"处理中";
  return /[0-9]+\s*%/.test(s)?s:(s+" "+pct+"%");
}
function hgUpdSmokeText(v){
  if(v&&typeof v==="object"){
    const parts=[];
    if(v.pass!==undefined)parts.push("通过 "+v.pass);
    if(v.fail!==undefined)parts.push("失败 "+v.fail);
    if(v.total!==undefined&&v.pass===undefined&&v.fail===undefined)parts.push("用例 "+v.total);
    if(!parts.length)parts.push(JSON.stringify(v));
    const at=v.at||v.time||v.finished_at||v.updated_at||"";
    if(at)parts.push(String(at));
    return parts.join(" · ");
  }
  return String(v);
}
function hgUpdRender(r){
  if(!r)return;
  const $cur=$("hgUpdCur");
  if($cur)$cur.textContent=r.current_version||r.updated_version||"—";
  const $rp=$("hgUpdRepo");
  if($rp)$rp.textContent=r.repo||"sunnysky123/hongguo-web";
  const $ch=$("hgUpdChannel");
  if($ch)$ch.textContent=r.node_source||r.node_bin||"—";
  const $lc=$("hgUpdLast");
  if($lc)$lc.textContent=r.last_check?new Date(r.last_check*1000).toLocaleString():"—";
  const u=r.update||{};
  const avail=!!u.update_available;
  const badge=$("hgUpdBadge");
  if(badge){
    badge.textContent=avail?("发现新版本 v"+(u.version||"")):(u.version?("已是最新 v"+u.version):"已是最新");
    badge.className="hgx-badge "+(avail?"q":"ok");
  }
  hgUpdShow("hgUpdBadgeWrap",!!(r.current_version||r.status||u.version));
  const busy=["checking","downloading","installing"].includes(r.status);
  if(busy&&r.progress!==undefined&&r.progress!==null){
    hgUpdShow("hgUpdProg",true);
    const pct=hgUpdPct(r.progress);
    const bar=$("hgUpdBar");if(bar)bar.style.width=pct+"%";
    const pt=$("hgUpdProgTxt");
    if(pt)pt.textContent=hgUpdProgLabel(r.progress,pct)+" · 内核替换完成后服务会自动重启，管理页稍后刷新即可";
  }else{hgUpdShow("hgUpdProg",false);}
  /* 冒烟测试结果位：仅当后端确实返回了结果字段时才展示，不伪造 */
  const smoke=(r.selftest!==undefined?r.selftest:(r.smoke_test!==undefined?r.smoke_test:r.smoke));
  const sb=$("hgUpdSmoke");
  if(sb){
    if(smoke!==undefined&&smoke!==null&&smoke!==""){
      const txt=hgUpdSmokeText(smoke);
      sb.innerHTML='<span class="hgx-badge ok">冒烟测试</span><span class="hgx-d" style="margin-top:0"></span>';
      const span=sb.lastElementChild;
      if(span)span.textContent=txt.slice(0,400);
      sb.style.display="";
    }else{sb.style.display="none";}
  }
  const nt=String(u.notes||"").trim();
  const log=$("hgUpdLogWrap"),notes=$("hgUpdNotes");
  if(log&&notes){
    if(nt){notes.textContent=nt.slice(0,2000);log.style.display="";}
    else{log.style.display="none";}
  }
  const hint=$("hgUpdHint");
  if(hint){
    if(r.status==="error")hint.textContent="检查失败："+(r.last_error||"无法访问 GitHub");
    else if(r.status==="done"){
      const dv=r.updated_version||r.current_version||"";
      hint.textContent=dv?("内核已更新到 v"+dv+"，服务正在重启，稍后刷新页面。"):"内核更新完成，服务正在重启，稍后刷新页面。";
    }
    else if(busy)hint.textContent="正在处理更新，请勿关闭管理页。";
    else hint.textContent="点「检查更新」读取当前版本与发行信息；更新进度仅在下载/安装进行中出现。";
  }
  const run=$("hgUpdRunBtn");
  if(run)run.disabled=!!busy;
}
async function hgUpdInit(force){
  if(HG_UPD_READY&&!force)return;
  try{
    const r=await jget("/v/api/ext/hongguo/kernel/update/status");
    HG_UPD_READY=true;
    if(r&&(r.current_version||r.status))hgUpdRender(r);
  }catch(e){HG_UPD_READY=false;}
}
async function hgUpdCheck(){
  const b=$("hgUpdCheckBtn");
  if(b){b.disabled=true;b.textContent="检查中…";}
  try{
    const r=await jget("/v/api/ext/hongguo/kernel/update/check?force=1");
    hgUpdRender(r);
    const u=r.update||{};
    if(r.status==="error")hgMsg("检查失败："+(r.last_error||"无法访问 GitHub"),false);
    else if(u.update_available)hgMsg("发现新版本 v"+u.version);
    else hgMsg("检查完成：已是最新版本"+(u.version?" v"+u.version:""));
  }catch(e){
    hgMsg("检查更新失败："+e.message,false);
  }finally{
    if(b){b.disabled=false;b.textContent="检查更新";}
  }
}
async function hgUpdRun(btn){
  if(!confirm("将从上游 hongguo-web 下载 Linux-x64 内核包，仅替换 kernel/hongguo 代码层。\n\n更新期间服务会短暂停止并自动重启（约十几秒，红果短剧暂时不可用）；扩展本体、播放记录与内核自身配置会保留，失败会自动回滚旧内核。\n\n确定立即更新内核？"))return;
  if(btn){btn.disabled=true;btn.textContent="开始更新…";}
  try{
    const rr=await fetch("/v/api/ext/hongguo/kernel/update/now",{method:"POST",
      headers:{"Content-Type":"application/json","x-fnmedia-admin":"1"},
      body:JSON.stringify({confirm:true})});
    const r=await rr.json();
    if(r.code!==0){alert(r.msg||"内核更新启动失败");if(btn){btn.disabled=false;btn.textContent="一键更新";}return;}
    hgUpdPoll();
  }catch(e){
    alert("内核更新启动失败："+e.message);
    if(btn){btn.disabled=false;btn.textContent="一键更新";}
  }
}
async function hgUpdPoll(){
  try{
    const r=await jget("/v/api/ext/hongguo/kernel/update/status");
    hgUpdRender(r);
    if(["checking","downloading","installing"].includes(r.status)){
      HG_UPD_TIMER=setTimeout(hgUpdPoll,1500);
    }else{
      HG_UPD_TIMER=null;
      const b=$("hgUpdRunBtn");
      if(b){b.disabled=false;b.textContent="一键更新";}
    }
  }catch(e){HG_UPD_TIMER=null;}
}
/* 来源计数随 chips 选中态变化自动刷新（纯前端观察，不改来源接口） */
(function(){
  const boot=function(){
    hgSrcCount();hgSyncQualityBadge();
    const box=document.getElementById("hgSources");
    if(!box||typeof MutationObserver!=="function")return;
    new MutationObserver(hgSrcCount).observe(box,{childList:true,attributes:true,subtree:true,attributeFilter:["class"]});
  };
  if(document.readyState==="loading")document.addEventListener("DOMContentLoaded",boot);
  else boot();
  const _ls=window.hgLoadStatus;
  if(typeof _ls==="function"){
    window.hgLoadStatus=function(){
      const r=_ls.apply(this,arguments);
      try{hgSyncQualityBadge();setTimeout(hgSrcCount,0);}catch(e){}
      return r;
    };
  }
  const _sl=window.hgSaveLibrary;
  if(typeof _sl==="function"){
    window.hgSaveLibrary=function(){
      const r=_sl.apply(this,arguments);
      try{setTimeout(function(){hgSyncQualityBadge();hgSrcCount();},300);}catch(e){}
      return r;
    };
  }
  setTimeout(function(){hgUpdInit(false);},400);
})();

/* ---------- 页面切换 ---------- */
async function switchPage(page){
  $$(".page").forEach(el=>el.classList.toggle("active",el.id==="page-"+page));
  $$("[data-page]").forEach(el=>el.classList.toggle("active",el.dataset.page===page));
  const navItem=$$("#nav [data-page]").find(el=>el.dataset.page===page);
  if(navItem&&$("currentPageName"))$("currentPageName").textContent=navItem.textContent.trim();
  window.scrollTo(0,0);
  if(page!=="overview")stopLivePoll();
  if(page==="overview"){renderOverview();startLivePoll();}
  if(page==="library"){
    try{lpLoad();}catch(e){}
    Promise.all([loadLibs(),loadAccounts(),loadCustomLibs()]).then(()=>{
      renderLibrary();renderLibManage();renderAcl();
      if($("libPlacement")){
        $("libPlacement").value=LIBMETA.placement;
        $("anchorWrap").style.display=LIBMETA.placement==="after"?"":"none";
        if(LIBMETA.placement==="after")loadLocalLibs();
      }
      try{lpLoad();}catch(e){}
    });
  }
  if(page==="sources"){try{await refreshSources();}catch(e){}try{loadHealth();}catch(e){}try{renderQuality();}catch(e){}
  }
  if(page==="hongguo"){try{renderHongguo();}catch(e){}}
  if(page==="data"){try{loadCacheStatus();}catch(e){}try{loadOnline();}catch(e){}}
  if(page==="network"){try{if(typeof initSubProxy==="function")initSubProxy();}catch(e){}try{initSrcProxy();}catch(e){}if($("updProxy"))$("updProxy").value=(CFG&&CFG.update_proxy)||"";}
  if(page==="playback"){try{loadAdfilter();}catch(e){}}
  if(page==="importsub"){try{if(!CFG)await loadStatus();}catch(e){}try{if(typeof loadDrpyMgmt==="function")loadDrpyMgmt();}catch(e){}}
  const more=$("moreNav"),moreBtn=$("moreNavBtn");
  if(more)more.classList.remove("show");
  if(moreBtn){moreBtn.classList.toggle("active",["importsub","pan","search","network","data","about"].includes(page));moreBtn.setAttribute("aria-expanded","false");}
}
function toggleMoreNav(){const m=$("moreNav");if(!m)return;const show=m.classList.toggle("show");const b=$("moreNavBtn");if(b)b.setAttribute("aria-expanded",show?"true":"false");}
$$("[data-page]").forEach(b=>b.addEventListener("click",()=>switchPage(b.dataset.page)));

document.addEventListener("DOMContentLoaded",()=>{
  const ps=document.getElementById("updProxySave");
  if(ps)ps.addEventListener("click",async()=>{
    const v=(document.getElementById("updProxy").value||"").trim();
    if(v && !/^(https?|socks5h?):\/\//.test(v)){alert("代理地址需以 http:// 或 https:// 或 socks5:// 开头");return;}
    try{
      const r=await jpost("/v/api/ext/config",{update_proxy:v});
      if(r&&r.code===0){if(CFG)CFG.update_proxy=v;ps.textContent="已保存 ✓";setTimeout(()=>ps.textContent="保存代理",1500);}
      else{alert("保存失败："+((r&&r.msg)||"未知错误"));}
    }catch(e){alert("保存失败："+e.message);}
  });
  // 回填已保存的更新代理
  (async()=>{try{
    const r=await jget("/v/api/ext/status");
    const inp=document.getElementById("updProxy");
    if(inp&&r.config&&r.config.update_proxy)inp.value=r.config.update_proxy;
  }catch(e){}})();
  // TMDB 设置：回填 + 保存 + 测试
  (async()=>{try{
    const r=await jget("/v/api/ext/status");
    const c=r.config||{};
    const en=document.getElementById("tmdbEnabled"),k=document.getElementById("tmdbKey");
    if(en)en.checked=c.tmdb_enabled!==false;
    const db=document.getElementById("doubanEnabled");
    if(db)db.checked=c.douban_enabled!==false;
    if(k&&c.tmdb_api_key)k.value=c.tmdb_api_key;
  }catch(e){}})();
  const tmdbSave=document.getElementById("tmdbSave");
  if(tmdbSave)tmdbSave.addEventListener("click",async()=>{
    const en=document.getElementById("tmdbEnabled").checked;
    const db=document.getElementById("doubanEnabled").checked;
    const k=(document.getElementById("tmdbKey").value||"").trim();
    if(k && !/^[0-9a-fA-F]{32}$/.test(k)){alert("TMDB API Key 应为 32 位十六进制字符");return;}
    try{
      const r=await jpost("/v/api/ext/config",{tmdb_enabled:en,douban_enabled:db,tmdb_api_key:k});
      if(r&&r.code===0){toast("TMDB 设置已保存");const st=document.getElementById("tmdbStatus");if(st)st.textContent="已保存。富化后台异步生效，详情/历史逐步完善。";}
      else{alert("保存失败："+((r&&r.msg)||"未知错误"));}
    }catch(e){alert("保存失败："+e.message);}
  });
  const tmdbTest=document.getElementById("tmdbTest");
  if(tmdbTest)tmdbTest.addEventListener("click",async()=>{
    const st=document.getElementById("tmdbStatus");
    if(st)st.textContent="正在测试 TMDB 连接…";
    try{
      const r=await jget("/v/api/ext/tmdb/test");
      if(st)st.textContent=(r&&r.code===0)?""+(r.msg||"TMDB 连接正常"):""+((r&&r.msg)||"连接失败");
    }catch(e){if(st)st.textContent="测试失败："+e.message;}
  });
  const doubanTest=document.getElementById("doubanTest");
  if(doubanTest)doubanTest.addEventListener("click",async()=>{
    const st=document.getElementById("tmdbStatus");
    if(st)st.textContent="正在测试豆瓣连接…";
    try{
      const r=await jget("/v/api/ext/douban/test");
      if(st)st.textContent=(r&&r.code===0)?""+(r.msg||"豆瓣连接正常"):""+((r&&r.msg)||"连接失败");
    }catch(e){if(st)st.textContent="测试失败："+e.message;}
  });
});

/* ---------- 概览 ---------- */
/* ---------- 本设备识别（自检） ---------- */
async function loadWhoami(){
  try{
    const r=await jget("/v/api/ext/whoami");const d=r.data||{};
    const kindMap={tv:"TV / 电视盒子",android:"Android 手机 / 平板",ios:"iPhone / iPad",web:"Web 浏览器",unknown:"未识别设备"};
    $("ovClientKind").textContent=d.label||"-";
    $("ovClient").textContent=kindMap[d.kind]||d.kind||"未知设备";
    $("ovClientModel").textContent=(d.is_mobile?"移动端":"桌面端")+(d.kind==="web"?" · 网页版":"");
    $("ovClientStrict").textContent=d.strict_card?"严格字段规整":"宽松字段";
    $("ovClientUa").textContent=d.ua||"";
  }catch(e){$("ovClient").textContent="识别失败";$("ovClientModel").textContent=String(e);}
}

/* ---------- 实时播放诊断 ---------- */
let LIVE_TIMER=null;
const LIVE_STAGE={library:"媒体库",browse:"片单",search:"搜索",detail:"详情",
  season:"季",episode:"选集",streams:"线路",play:"起播",media:"播放",
  hls:"清单",seg:"分片",direct:"直链",favorite:"收藏",history:"历史"};
const LIVE_ORIGIN={local:"插件构造",mixed:"合并官方",upstream:"透传官方",redirect:"重定向"};
function ago(a){return a<5?"刚刚":a<60?Math.floor(a)+"秒前":Math.floor(a/60)+"分前";}
function liveOrigin(o){return esc(LIVE_ORIGIN[o]||o||"未知");}
async function loadLive(){
  if(!document.getElementById("liveDevices"))return;
  let d;
  try{d=(await jget("/v/api/ext/live")).data||{devices:[]};}
  catch(e){$("liveState").textContent="连接失败";$("livePulse").className="dot bad";return;}
  $("liveState").textContent="实时";$("livePulse").className="dot ok";
  LIVE_NOW=d.now||Date.now()/1000;
  const devs=d.devices||[],summary=$("liveSummary");
  const reqN=devs.reduce((n,dv)=>n+(dv.reqs||0),0),errN=devs.reduce((n,dv)=>n+(dv.errors||0),0);
  if(summary)summary.innerHTML=`<span><strong>${devs.length} 台设备</strong> · <strong>${reqN} 次请求</strong></span><span>最近 30 分钟 · <strong>${errN} 次错误</strong></span>`;
  if(!devs.length){
    $("liveDevices").innerHTML='<div class="now-playing"><div class="now-label">最近 30 分钟</div><h3 class="now-title">暂无播放活动</h3><div class="now-meta">在电视、手机或网页播放一部影片后，这里会显示实时链路</div></div>';
    renderDiagnosis(devs);return;
  }
  const focus=devs.find(dv=>dv.session)||devs[0],sess=focus.session||null;
  const latest=(focus.events||[])[0]||{},stage=(sess&&sess.stage)||latest.stage||"play";
  const title=(sess&&sess.title)||latest.title||"在线播放",latestStatus=latest.status||"—";
  const stages=[["library","媒体库"],["detail","详情"],["streams","线路"],["play","起播"],["seg","分片"]];
  const stageIndex=st=>["seg","media","hls","direct"].includes(st)?4:(st==="play"?3:(st==="streams"?2:(["detail","season","episode","favorite","history"].includes(st)?1:0)));
  const current=stageIndex(stage);
  const chain=stages.map(([key,label],i)=>`<div class="chain-step ${i<current?"done":(i===current?"current":"")}"><span class="chain-dot"></span>${label}</div>`).join("");
  const statusClass=Number(latestStatus)>=400?"bad":"ok";
  const nowHtml=`<div class="now-playing"><div class="now-top"><div><div class="now-label">${sess?"当前播放":"最近活动"}</div><h3 class="now-title">${esc(title)}</h3>
    <div class="now-meta">${esc(focus.label||focus.kind||"设备")} · ${liveOrigin(latest.origin||"local")} · ${LIVE_STAGE[stage]||stage}${sess&&sess.error?" · 播放异常":""}</div></div>
    <div class="response"><strong class="status-code ${statusClass}">${esc(latestStatus)}</strong><span>最近响应</span></div></div>
    <div class="playback-chain" aria-label="当前播放链路">${chain}</div></div>`;
  const events=devs.flatMap(dv=>(dv.events||[]).map(e=>({...e,device:dv.label||dv.kind||"设备"})))
    .sort((a,b)=>(b.t||0)-(a.t||0)).slice(0,6);
  const rows=events.map(e=>{
    const bad=Number(e.status)>=400;
    return `<tr><td class="status-code ${bad?"bad":"ok"}">${esc(e.status||"—")}</td><td>${liveOrigin(e.origin)}</td><td>${LIVE_STAGE[e.stage]||esc(e.stage||"—")}</td>
      <td class="content-cell">${esc(e.title||"在线播放")}<span class="event-device">${esc(e.device)}</span></td><td>${ago(LIVE_NOW-(e.t||LIVE_NOW))}</td></tr>`;
  }).join("");
  const table=`<table class="activity-table" aria-label="最近播放请求"><thead><tr><th>状态</th><th>来源</th><th>环节</th><th>内容</th><th>时间</th></tr></thead><tbody>${rows||'<tr><td colspan="5" class="muted">暂无请求记录</td></tr>'}</tbody></table>`;
  const details=devs.map(dv=>`<div class="device-detail"><strong>${esc(dv.label||dv.kind||"设备")}</strong> · ${esc(dv.ip||"未知地址")} · ${dv.reqs||0} 次请求 · ${dv.errors||0} 次错误<div class="ua-detail">${esc(dv.ua||"未知 UA")}</div></div>`).join("");
  $("liveDevices").innerHTML=nowHtml+table+`<details class="device-details"><summary>设备与 UA 详情</summary>${details}</details>`;
  renderDiagnosis(devs);
}

/* ---------- 错误自动归因 ---------- */
let LIVE_DATA=[];let LIVE_NOW=0;
const STAGE_NAME={library:"媒体库",browse:"片单",search:"搜索",detail:"详情",
  season:"季",episode:"选集",streams:"线路",play:"起播",media:"播放",
  hls:"清单",seg:"分片",direct:"直链",favorite:"收藏",history:"历史"};
// 归因规则：按 阶段+状态+来源 推断根因与建议
function diagnoseDevice(dv){
  const errs=(dv.events||[]).filter(e=>e.err);
  if(!errs.length)return null;
  const byCode={};errs.forEach(e=>byCode[e.status]=(byCode[e.status]||0)+1);
  const first=errs[errs.length-1]; // 时间最早的错误
  const last=errs[0];
  let cause="",fix="",severity="warn";
  const st=last.status, stage=last.stage, origin=last.origin;
  if(st===403){
    if(["seg","hls","direct","media"].includes(stage)){cause="源站/CDN 鉴权拒绝（防盗链或链接过期）";fix="该资源站该线路受限，请切换其它线路或换源；属源站问题，非插件故障。";}
    else if(origin==="upstream"){cause="飞牛官方后端返回 403（权限/登录态）";fix="检查飞牛账号登录与媒体库访问权限。";}
    else{cause="请求被拒绝（403）";fix="重试或更换线路。";}
  }else if(st===404){
    if(["hls","seg","direct","media"].includes(stage)){cause="该线路解析不出可播地址（片源失效/无 HLS）";fix="播放源本身问题：请切换线路或换一个同名资源。";severity="src";}
    else if(stage==="detail"||stage==="browse"){cause="条目尚未解析出片源或已失效";fix="稍后重试，或用顶部搜索同名资源。";}
    else{cause="资源不存在（404）";fix="刷新或换源。";}
  }else if(st===502||st===504){
    cause=stage==="seg"?"分片上游抓取失败/超时":"插件向上游或资源站取数失败（502/504）";
    fix="资源站临时抖动，通常会自动重试；若反复出现请切换线路/源。";
  }else if(st===503){cause="暂无可播片源";fix="该条目暂未匹配到可播资源，稍后再试或搜索同名。";}
  else if(st===500){cause="服务端处理错误（500）";fix="请连同下方诊断信息反馈，多为某个异常响应头/数据形态，会持续完善兼容。";severity="err";}
  else if(origin==="upstream"&&st>=400){cause=`飞牛官方后端返回 ${st}`;fix="非插件注入路径，检查官方服务/网络。";}
  else{cause=`请求失败（HTTP ${st}，环节：${STAGE_NAME[stage]||stage}）`;fix="重试；如反复出现请复制诊断信息反馈。";}
  return {dv,cause,fix,severity,st,stage:STAGE_NAME[stage]||stage,
    at:last?ago(LIVE_NOW-last.t):"",count:errs.length,byCode};
}
function renderDiagnosis(devs){
  LIVE_DATA=devs;
  const box=$("liveDiagnosis");if(!box)return;
  const findings=devs.map(diagnoseDevice).filter(Boolean);
  if(!findings.length){box.innerHTML="";return;}
  box.innerHTML=findings.slice(0,3).map(f=>{
    const color=f.severity==="err"?"var(--err)":(f.severity==="src"?"var(--accent)":"var(--warn)");
    return `<div class="diag" style="border-left:2px solid ${color}">
      <div><b style="color:${color}">${esc(f.dv.label)}</b> · ${esc(f.stage)} · ${f.count} 次错误
        ${f.dv.session&&f.dv.session.title?(" · "+esc(f.dv.session.title)):""}</div>
      <div class="sm" style="margin-top:4px"><b>归因：</b>${esc(f.cause)}</div>
      <div class="sm muted" style="margin-top:4px"><b>建议：</b>${esc(f.fix)}</div>
    </div>`;
  }).join("");
}
async function copyDiagnosis(){
  try{
    const devs=LIVE_DATA;
    const now=new Date();
    const lines=[];
    lines.push("影视扩展 播放诊断 · "+now.toLocaleString());
    lines.push("服务: "+location.host+" · 设备数 "+devs.length);
    devs.forEach((dv,i)=>{
      lines.push("");
      lines.push(`[${i+1}] ${dv.label} · ${dv.ip} · 请求${dv.reqs} 错误${dv.errors} · 最近${ago(dv.ago)}`);
      lines.push("UA: "+dv.ua);
      if(dv.session)lines.push("当前: "+(dv.session.title||"")+" · 环节"+(STAGE_NAME[dv.session.stage]||dv.session.stage)+(dv.session.error?(" · 异常 "+dv.session.error):" · 正常"));
      const f=diagnoseDevice(dv);
      if(f){lines.push("归因: "+f.cause);lines.push("建议: "+f.fix);}
      (dv.events||[]).slice(0,12).reverse().forEach(e=>{
        lines.push(`  ${e.status} [${e.origin}] ${STAGE_NAME[e.stage]||e.stage} ${e.p.replace(/[&<>]/g,"")} ${e.note||""}`);
      });
    });
    const text=lines.join("\n");
    try{await navigator.clipboard.writeText(text);}
    catch(_){const ta=document.createElement("textarea");ta.value=text;document.body.appendChild(ta);ta.select();document.execCommand("copy");ta.remove();}
    toast("诊断信息已复制，可直接粘贴反馈");
  }catch(e){toast("复制失败："+e,"fail");}
}
function startLivePoll(){ if(LIVE_TIMER)return; LIVE_TIMER=setInterval(loadLive,3000); loadLive(); }
function stopLivePoll(){if(LIVE_TIMER){clearInterval(LIVE_TIMER);LIVE_TIMER=null;}}

function renderOverview(){
  if(!STATUS)return;
  const c=STATUS.charts&&STATUS.charts.counts||{};
  const hotN=(c.movie||0)+(c.tv||0)+(c.anime||0)+(c.variety||0);
  $("ovSrcN").textContent=CFG.sources.filter(s=>s.enabled).length;
  $("ovSrcMeta").textContent=`共 ${CFG.sources.length} 个已配置`;
  $("ovCacheN").textContent=STATUS.cached_titles||0;
  $("ovHotN").textContent=hotN;
  $("ovHotBreakdown").textContent=`电影 ${c.movie||0} · 剧集 ${c.tv||0} · 动漫 ${c.anime||0} · 综艺 ${c.variety||0}`;
  const cats=(STATUS.catalog&&STATUS.catalog.categories)||{};
  $("ovCatN").textContent=Object.values(cats).filter(x=>x.routes>0).length+"/4";
  $("ovHotMeta").textContent=(STATUS.charts&&STATUS.charts.refreshing?"正在刷新榜单":"榜单最近刷新："+fmtTs(STATUS.charts&&STATUS.charts.updated_at))
    +` · 数据源 ${(STATUS.charts&&STATUS.charts.provider_ok)||0}/${(STATUS.charts&&STATUS.charts.provider_total)||0}`
    +(STATUS.charts&&STATUS.charts.last_error?(" · "+STATUS.charts.last_error):"");
}

/* ---------- 虚拟媒体库 ---------- */
let LIBS=[];
let LIBMETA={placement:"front",order:[],anchor:""};
let LOCALLIBS=[];
let ACCOUNTS=null;
/* ---------- 自建影视分类库：先选分类 + 在线来源，再生成独立库卡 ---------- */
let CLLIB={items:[],cats:[],modes:[]};
function clItem(id){return (CLLIB.items||[]).find(x=>x.id===id)||{};}
function clModeHint(){
  const sel=$("clMode"),box=$("clModeDesc");
  if(!sel||!box)return;
  const m=(CLLIB.modes||[]).find(x=>x.value===sel.value);
  box.textContent=m?m.desc:"";
}
async function loadCustomLibs(){
  try{const r=await jget("/v/api/ext/lib/custom");CLLIB=r.data||{items:[],cats:[],modes:[]};}
  catch(e){CLLIB={items:[],cats:[],modes:[]};}
  const cs=$("clCat"),ms=$("clMode");
  const cats=CLLIB.cats||[],modes=CLLIB.modes||[];
  if(cs&&cs.options.length!==cats.length)
    cs.innerHTML=cats.map(o=>`<option value="${o.value}">${esc(o.label)}</option>`).join("");
  if(ms&&ms.options.length!==modes.length)
    ms.innerHTML=modes.map(o=>`<option value="${o.value}">${esc(o.label)}</option>`).join("");
  clModeHint();
  const box=$("customLibs");if(!box)return;
  const items=CLLIB.items||[];
  box.innerHTML=items.length?items.map(L=>`<div class="lib" data-g="${L.guid}">
      <div class="ic">${icon(L.cat||"folder")}</div>
      <div style="flex:1;min-width:0"><div class="t">${esc(L.title)}</div>
        <div class="c">${esc(L.cat_label)} · ${esc(L.mode_label)} · ${L.count?(L.count+" 条目"):(L.mode==="catalog"?"待建库（需先在资源站页建立分类路由）":"待建库")}</div></div>
      <label class="pin" title="在飞牛影视媒体库列表中显示/隐藏">
        <input type="checkbox" ${L.hidden?"":"checked"} onchange="toggleCustomLib('${L.key}',this)"/>显示</label>
      <button class="small" onclick="renameCustomLib('${L.id}')">改名</button>
      <button class="small" onclick="deleteCustomLib('${L.id}')">删除</button>
    </div>`).join(""):`<div class="hint">还没有自建分类库：库卡由后端按分类与在线来源生成，这里只在已存在时提供改名 / 删除 / 影视端显隐。</div>`;
}
async function createCustomLib(){
  const cat=$("clCat")?$("clCat").value:"",mode=$("clMode")?$("clMode").value:"";
  const title=$("clTitle")?$("clTitle").value.trim():"";
  const st=$("clStatus");
  try{
    const r=await jpost("/v/api/ext/lib/custom/create",{title,cat,mode});
    if(r.code===0){
      if($("clTitle"))$("clTitle").value="";
      if(st)st.textContent="已新建「"+(r.data&&r.data.title||title)+"」，到飞牛影视里刷新媒体库即可看到。";
      toast("分类库已创建");await loadCustomLibs();await loadLibs();renderLibrary();
      if(typeof lpCloseNew==="function")lpCloseNew();
    }else{toast(r.msg||"创建失败","fail");if(st)st.textContent=r.msg||"";}
  }catch(e){toast("创建失败","fail");}
}
async function renameCustomLib(id){
  const it=clItem(id);
  const t=prompt("新的库名称（留空则用分类名）",it.title||"");
  if(t===null)return;
  try{
    const r=await jpost("/v/api/ext/lib/custom/rename",{id,title:t});
    if(r.code===0){toast("已改名");await loadCustomLibs();await loadLibs();}
    else toast(r.msg||"改名失败","fail");
  }catch(e){toast("改名失败","fail");}
}
async function deleteCustomLib(id){
  const it=clItem(id);
  if(!confirm("删除分类库「"+(it.title||id)+"」？\n只删除这张库卡，内建榜单/海量库与官方媒体库都不受影响。"))return;
  try{
    const r=await jpost("/v/api/ext/lib/custom/delete",{id});
    if(r.code===0){toast("已删除");await loadCustomLibs();await loadLibs();renderLibrary();}
    else toast(r.msg||"删除失败","fail");
  }catch(e){toast("删除失败","fail");}
}
async function toggleCustomLib(key,el){
  try{
    const r=await jpost("/v/api/ext/lib/visibility",{key,hidden:!el.checked});
    if(r.code===0)toast(el.checked?"已显示":"已隐藏");
    else{el.checked=!el.checked;toast(r.msg||"设置失败","fail");}
  }catch(e){el.checked=!el.checked;toast("设置失败","fail");}
}

async function loadLibs(){
  try{const r=await jget("/v/api/ext/libs");LIBS=(r.data&&r.data.libs)||[];
    LIBMETA={placement:r.data&&r.data.placement||"front",order:(r.data&&r.data.order)||[],anchor:(r.data&&r.data.anchor)||""};
    if($("catEnabled"))$("catEnabled").checked=!!(r.data&&r.data.catalog_enabled);
  }catch(e){LIBS=[];}
  if(typeof buildChips==="function")buildChips();
}
function catKeyOf(title){
  if(/电影/.test(title))return "movie"; if(/剧/.test(title))return "tv";
  if(/动漫|番/.test(title))return "anime"; if(/综艺/.test(title))return "variety"; return "";
}
function libCardHtml(L,ic){
  return `<div class="lib" data-g="${L.guid}"><div class="ic">${icon(ic)}</div>
    <div style="flex:1;min-width:0"><div class="t">${esc(L.title)}</div>
      <div class="c">${L.group==="hot"?(L.count+" 条"):(L.count?("路由 "+L.count):"建库中…")}</div></div>
    <label class="pin" title="在飞牛影视媒体库列表中置顶">
      <input type="checkbox" ${L.pinned?"checked":""} onchange="togglePin('${L.guid}',this)"/>置顶</label>
  </div>`;
}
async function togglePin(guid,el){
  try{
    const r=await jpost("/v/api/ext/lib/pin",{guid,pinned:el.checked});
    if(r.code===0){toast(el.checked?"已置顶":"已取消置顶");LIBS.forEach(x=>{if(x.guid===guid)x.pinned=el.checked;});}
    else{el.checked=!el.checked;toast(r.msg||"设置失败","fail");}
  }catch(e){el.checked=!el.checked;toast("设置失败","fail");}
}
function orderedManageLibs(){
  const rest=LIBS.filter(L=>!(LIBMETA.order||[]).includes(L.key));
  const head=(LIBMETA.order||[]).map(k=>LIBS.find(L=>L.key===k)).filter(Boolean);
  return head.concat(rest);
}
function renderLibManage(){
  const box=$("libManage"); if(!box)return;
  const arr=orderedManageLibs().filter(L=>!lpT4Key(L));
  const kindIcon=L=>({chart:"chart",catalog:"globe",standalone:"source","guard-native":"folder",guard:"folder",xlib:"cloud",t4:"puzzle"}[L.kind]||"folder");
  if(!arr.length){box.innerHTML='<div class="lv-empty">暂无可排序的虚拟媒体库</div>';return;}
  box.innerHTML=arr.map(L=>`
    <div class="lv-row" data-key="${L.key}">
      <button type="button" class="lv-grip" draggable="true" title="拖动调整顺序">⋮⋮</button>
      <span class="ic">${icon(kindIcon(L))}</span>
      <span class="nm" title="${esc(L.title)}">${esc(L.title)}</span>
      <button type="button" class="lv-sw ${L.hidden?"":"on"}" title="${L.hidden?"已停用，点击启用":"已启用，点击停用"}" onclick="toggleLibVisible('${L.key}',this)"></button>
    </div>`).join("");
  lvBindDrag(box);
}
async function moveLib(key,dir){
  const arr=orderedManageLibs().filter(L=>!lpT4Key(L)),keys=arr.map(L=>L.key);
  const i=keys.indexOf(key),j=i+dir;
  if(i<0||j<0||j>=keys.length)return;
  [keys[i],keys[j]]=[keys[j],keys[i]];
  const nextOrder=lvOrderWithT4(keys);
  LIBMETA.order=nextOrder;
  const r=await jpost("/v/api/ext/lib/order",{order:nextOrder,placement:LIBMETA.placement});
  if(r.code===0){await loadLibs();renderLibrary();toast("顺序已保存");}else toast(r.msg||"排序保存失败","fail");
}
async function toggleLibVisible(key,el){
  const isCk=!!(el&&el.type==="checkbox");
  const want=isCk?!!el.checked:!(el&&el.classList&&el.classList.contains("on"));
  try{
    const r=await jpost("/v/api/ext/lib/visibility",{key,hidden:!want});
    if(r.code===0){
      const L=LIBS.find(x=>x.key===key);if(L)L.hidden=!want;
      if(el&&el.classList&&!isCk)el.classList.toggle("on",want);
      toast(want?"已设为显示":"已隐藏（所有账号不可见）");
      try{lpLoad();}catch(e){}
    }else{
      if(isCk)el.checked=!el.checked;
      toast(r.msg||"设置失败","fail");
    }
  }catch(e){
    if(isCk)el.checked=!el.checked;
    toast("设置失败","fail");
  }
}
async function loadLocalLibs(){
  try{const r=await jget("/v/api/ext/local-libs");LOCALLIBS=(r.data||[]);
    const sel=$("libAnchor"); if(!sel)return;
    const cur=LIBMETA.anchor;
    sel.innerHTML=LOCALLIBS.map(L=>`<option value="${L.guid}" ${L.guid===cur?"selected":""}>${esc(L.title||L.guid.slice(0,8))}</option>`).join("");
    if(cur&&!LOCALLIBS.some(L=>L.guid===cur))sel.insertAdjacentHTML("afterbegin",`<option value="${cur}" selected>${cur.slice(0,10)}（可能已失效）</option>`);
  }catch(e){}
}
function onPlacementChange(){
  const p=$("libPlacement").value;
  $("anchorWrap").style.display=p==="after"?"":"none";
  if(p==="after"){loadLocalLibs().then(savePlacement);}else{savePlacement();}
}
async function savePlacement(){
  const p=$("libPlacement").value; LIBMETA.placement=p;
  const body={placement:p,order:LIBMETA.order};
  if(p==="after")body.anchor=($("libAnchor")||{}).value||LIBMETA.anchor||"";
  const r=await jpost("/v/api/ext/lib/order",body);
  if(r.code===0){LIBMETA.anchor=body.anchor||"";
    toast(p==="front"?"虚拟库将排在本地库之前":(p==="back"?"虚拟库将排在本地库之后":"已插到指定本地库之后"));}
  else toast(r.msg||"位置保存失败","fail");
}
async function loadAccounts(){
  try{ACCOUNTS=await jget("/v/api/ext/accounts");}catch(e){ACCOUNTS=null;}
  renderAcl();
}
function aclItems(){
  const d=(typeof ACCOUNTS!=="undefined"&&ACCOUNTS&&ACCOUNTS.data)||{};
  const libs=Array.isArray(d.libs)?d.libs:[];
  return [{k:"__online__",t:"在线搜索/片源"}].concat(libs.map(L=>({k:String(L.key),t:String(L.title||L.key)})));
}
function aclCardOf(guid){
  return document.querySelector('#aclBox .lv-acl-card[data-guid="'+guid+'"]');
}
function renderAcl(){
  const box=$("aclBox"); if(!box)return;
  if(!ACCOUNTS||!ACCOUNTS.data){box.innerHTML='<div class="lv-empty">账号信息加载失败，请稍后刷新。</div>';return;}
  const d=ACCOUNTS.data;
  if($("aclDefaultVisible"))$("aclDefaultVisible").checked=!!d.default_visible;
  if($("aclDefaultOnline"))$("aclDefaultOnline").checked=!!d.default_online;
  const items=aclItems(),users=Array.isArray(d.users)?d.users:[];
  if(!users.length){box.innerHTML='<div class="lv-empty">未发现飞牛影视账号（在飞牛系统「用户管理」创建并用该账号登录影视后出现）</div>';return;}
  box.innerHTML=users.map(u=>{
    const admin=!!u.is_admin;
    const acl=u.acl,configured=Array.isArray(acl);
    const allow=configured?new Set(acl):null;
    const dis=(admin||!configured)?"disabled":"";
    const chk=items.map(it=>{
      const on=allow?allow.has(it.k):(admin?true:(it.k==="__online__"?!!d.default_online:!!d.default_visible));
      return '<label class="lv-acl-item"><input type="checkbox" data-k="'+esc(it.k)+'" '+(on?"checked":"")+' '+dis+'/><span>'+esc(it.t)+'</span></label>';
    }).join("");
    return '<div class="lv-acl-card'+(admin?" is-admin":"")+'" data-guid="'+esc(u.guid)+'"'+(admin?' data-admin="1"':'')+'>'
      +'<div class="lv-acl-h"><span class="nm">'+esc(u.name)+'</span>'
      +(admin?'<span class="u-sub">（管理员始终全部可见）</span>':'')
      +'<span class="grow"></span>'
      +'<label class="lv-inline" title="开启后按该账号单独勾选可见媒体库"><input type="checkbox" data-act="mode" '+(configured?"checked":"")+' onchange="toggleAclMode(\''+u.guid+'\',this)"/><span>单独授权</span></label>'
      +'</div>'
      +'<p class="lv-note lv-acl-desc">'+(admin?'管理员账号始终可见全部虚拟媒体库与在线片源，不支持单独限制（仅作参考展示）：':(configured?'已启用「单独授权」：勾选该账号允许观看的媒体库；「在线搜索/片源」可独立控制：':'未启用「单独授权」：以下按默认策略预览，只读不可修改，开启「单独授权」后才能逐项勾选：'))+'</p>'
      +'<div class="lv-acl-body'+((admin||configured)?"":" is-free")+'" data-acl-libs="'+esc(u.guid)+'">'+chk+'</div>'
      +'<div class="lv-acl-foot"><span class="grow"></span><button type="button" class="lp-btn lp-btn-dark" '+((admin||!configured)?"disabled":"")+(admin?' title="管理员始终全部可见，无需单独配置"':'')+' onclick="saveAcl(\''+u.guid+'\')">保存该账号</button></div>'
      +'</div>';
  }).join("");
}
function toggleAclMode(guid,el){
  const card=aclCardOf(guid);
  if(!card||!el)return;
  const on=!!el.checked;
  const d=(typeof ACCOUNTS!=="undefined"&&ACCOUNTS&&ACCOUNTS.data)||{};
  const dv=!!d.default_visible,dol=!!d.default_online;
  const isAdmin=card.dataset.admin==="1";
  const body=card.querySelector(".lv-acl-body");
  if(body)body.classList.toggle("is-free",!on&&!isAdmin);
  Array.prototype.forEach.call(card.querySelectorAll(".lv-acl-body input[data-k]"),function(cb){
    cb.disabled=!on;
    if(!on)cb.checked=(cb.getAttribute("data-k")==="__online__")?dol:dv;
  });
  const btn=card.querySelector(".lv-acl-foot button");
  if(btn)btn.disabled=!on;
  if(!on){
    if(!window.confirm("关闭「单独授权」会清空该账号已保存的勾选，改为按默认策略生效。确定继续？")){
      el.checked=true;
      toggleAclMode(guid,el);
      return;
    }
    saveAclRaw(guid,null);
  }
}
async function saveAcl(guid){
  const card=aclCardOf(guid);
  if(!card)return;
  if(card.dataset.admin==="1"){toast("管理员始终全部可见，无需单独配置","fail");return;}
  const mode=card.querySelector('input[data-act="mode"]');
  if(mode&&!mode.checked){toast("请先勾选「单独授权」再保存","fail");return;}
  const allow=Array.prototype.slice.call(card.querySelectorAll(".lv-acl-body input[data-k]"))
    .filter(cb=>cb.checked)
    .map(cb=>cb.getAttribute("data-k"));
  await saveAclRaw(guid,allow);
}
async function saveAclRaw(guid,allow){
  const r=await jpost("/v/api/ext/account/acl",{guid,allow});
  if(r.code===0){toast("账号授权已保存");await loadAccounts();}else toast(r.msg||"保存失败","fail");
}
async function saveAclDefaults(){
  const r=await jpost("/v/api/ext/account/acl",{
    default_visible:$("aclDefaultVisible").checked,
    default_online:$("aclDefaultOnline").checked});
  if(r.code===0){toast("默认策略已保存");await loadAccounts();}else toast(r.msg||"保存失败","fail");
}
function renderLibrary(){
  if(!STATUS)return;
  $("hotEnabled").checked=CFG.hot_library_enabled!==false;
  if($("catEnabled"))$("catEnabled").checked=CFG.catalog_library_enabled!==false;
  if($("t4Enabled"))$("t4Enabled").checked=CFG.t4_library_enabled!==false;
  const t4=LIBS.find(x=>x.kind==="t4");
  if($("t4Libs"))$("t4Libs").innerHTML=t4?`<div class="lib"><div class="ic">${icon("puzzle")}</div><div><div class="t">${esc(t4.title)}</div><div class="c">${t4.count||0} 个插件</div></div></div>`:'<div class="hint">未配置 T4 源</div>';
  $("hotInterval").value=Math.round((CFG.hot_refresh_interval||21600)/3600);
  const c=STATUS.charts&&STATUS.charts.counts||{};
  const cats=(STATUS.catalog&&STATUS.catalog.categories)||{};
  const hotIc={movie:"movie",tv:"tv",anime:"anime",variety:"variety"};
  if(LIBS.length){
    $("hotLibs").innerHTML=LIBS.filter(x=>x.group==="hot").map(L=>libCardHtml(L,hotIc[catKeyOf(L.title)]||"chart")).join("");
    $("catLibs").innerHTML=LIBS.filter(x=>x.group==="catalog").map(L=>libCardHtml(L,"globe")).join("");
  }else{
    $("hotLibs").innerHTML=[["movie","movie","热门电影",c.movie||0],["tv","tv","热门剧集",c.tv||0],["anime","anime","动漫新番",c.anime||0],["variety","variety","热门综艺",c.variety||0]]
        .map(([k,ic,t,n])=>`<div class="lib"><div class="ic">${icon(ic)}</div><div><div class="t">${t}</div><div class="c">${n} 条</div></div></div>`).join("");
    $("catLibs").innerHTML=[["movie","海量电影"],["tv","海量剧集"],["anime","海量动漫"],["variety","海量综艺"]]
      .map(([k,t])=>{const n=(cats[k]||{}).routes||0;
        return `<div class="lib"><div class="ic">${icon("globe")}</div><div><div class="t">${t}</div><div class="c">${n?("路由 "+n):"建库中…"}</div></div></div>`;}).join("");
  }
  $("hotStatus").textContent=(STATUS.charts&&STATUS.charts.refreshing?"正在后台刷新榜单…":"最近刷新："+fmtTs(STATUS.charts&&STATUS.charts.updated_at))
    +` · 数据源 ${(STATUS.charts&&STATUS.charts.provider_ok)||0}/${(STATUS.charts&&STATUS.charts.provider_total)||0}`
    +(STATUS.charts&&STATUS.charts.last_error?(" · "+STATUS.charts.last_error):"");
}
function fmtTs(ts){if(!ts)return"尚未刷新";const d=new Date(ts*1000),p=n=>String(n).padStart(2,"0");
  return `${d.getFullYear()}-${p(d.getMonth()+1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;}
async function saveHotCfg(){
  const body={hot_library_enabled:$("hotEnabled").checked,
    hot_refresh_interval:Math.max(1,Math.min(24,parseInt($("hotInterval").value)||6))*3600};
  const r=await jpost("/v/api/ext/config",body);
  if(r.code===0){Object.assign(CFG,body);toast("热门设置已保存");await loadLibs();renderLibrary();}else toast(r.msg||"保存失败","fail");
}
async function saveCatCfg(){
  const body={catalog_library_enabled:$("catEnabled").checked};
  const r=await jpost("/v/api/ext/config",body);
  if(r.code===0){Object.assign(CFG,body);toast("海量四库设置已保存");await loadLibs();renderLibrary();}
  else toast(r.msg||"保存失败","fail");
}
async function saveT4Cfg(){
  const body={t4_library_enabled:$("t4Enabled").checked};
  const r=await jpost("/v/api/ext/config",body);
  if(r.code===0){Object.assign(CFG,body);toast("T4 选片设置已保存");await loadLibs();renderLibrary();}
  else toast(r.msg||"保存失败","fail");
}
async function refreshHot(){
  toast("开始刷新榜单…");
  const r=await jpost("/v/api/ext/hot/refresh",{});
  await loadStatus();await loadLibs();renderLibrary();
  toast(r.code===0?"榜单已刷新":(r.msg||"刷新失败"),r.code===0?"ok":"fail");
}

/* ---------- 片源质量 ---------- */
function renderQuality(){
  if(!STATUS)return;
  $("preferQ").checked=CFG.prefer_quality_source!==false;
  PRIO=STATUS.source_priority||{};
  const ov=CFG.source_priority||{};
  $("prioCount").textContent=Object.keys(ov).length+" 自定义";
  const rows=CFG.sources.filter(s=>!(s.runtime_unavailable||s.guard||s.spider_src
    ||(s.api||"").startsWith("guard://")||(s.api||"").startsWith("csprun://"))).map(s=>{
    const eff=PRIO[s.id]||0, custom=ov[s.id];
    const w=Math.max(4,Math.min(100,(eff+20)));
    return `<tr data-id="${s.id}">
      <td><div style="font-weight:500">${esc(s.name)} ${s.enabled?'':'<span class="muted sm">(停用)</span>'}</div>
        <div class="meta">${esc(s.api)}</div></td>
      <td><input type="number" class="prio-input" min="-100" max="100" data-prio
        value="${custom!=null?custom:''}" placeholder="${eff}"/></td>
      <td style="min-width:120px"><div class="prio-track"><div class="prio-bar" style="width:${w}%"></div></div>
        <span class="muted sm">${custom!=null?('自定义 '+custom):'默认 '+eff}</span></td></tr>`;
  }).join("");
  $("prioRows").innerHTML=rows||'<tr><td colspan="3" class="muted">暂无源</td></tr>';
}
function collectPriority(){const m={};$$("[data-prio]").forEach(inp=>{
  const v=inp.value.trim();if(v!=="")m[inp.closest("tr").dataset.id]=parseInt(v)||0;});return m;}
async function savePriority(){
  const r=await jpost("/v/api/ext/source/priority",{priority:collectPriority()});
  if(r.code===0){toast("权重已保存");await loadStatus();renderQuality();}else toast(r.msg||"保存失败","fail");
}
async function resetPriority(){
  const r=await jpost("/v/api/ext/source/priority",{priority:{}});
  if(r.code===0){toast("已恢复默认权重");await loadStatus();renderQuality();}else toast("失败","fail");
}
async function savePreferQ(){
  const r=await jpost("/v/api/ext/config",{prefer_quality_source:$("preferQ").checked});
  if(r.code===0){CFG.prefer_quality_source=$("preferQ").checked;toast("已保存");}else toast("失败","fail");
}


/* ---------- 资源站 ---------- */
function renderSources(){
  const all=CFG.sources;
  const q=($("srcFilter")?.value||"").trim().toLowerCase();
  const srcs=q?all.filter(s=>(s.name||"").toLowerCase().includes(q)||(s.api||"").toLowerCase().includes(q)):all;
  $("srcCount").textContent=all.filter(x=>x.enabled).length+"/"+all.length+" 启用";
  const collapsed=$("srcCollapseBar")?.classList.contains("collapsed");
  const PREVIEW=12;
  let view=srcs,hiddenNote="";
  if(collapsed&&!q&&srcs.length>PREVIEW){
    view=srcs.slice(0,PREVIEW);
    hiddenNote=`<tr><td colspan="7" class="muted sm" style="text-align:center">还有 ${srcs.length-PREVIEW} 个未展开</td></tr>`;
  }
  const bar=$("srcCollapseBar");
  if(bar){bar.style.display=srcs.length>PREVIEW?"flex":"none";
    $("srcCollapseTxt").textContent=collapsed?`展开完整列表（${srcs.length} 个）`:"收起列表";}
  $("srcRows").innerHTML=view.map(src=>{
    let extraCell="",extraTag="";
    const androidDep=isAndroidSourceUi(src);
    if(androidDep)extraTag='<span class="tag off" title="主线已移除安卓运行时，该历史源已停用">安卓源不可用</span>'+extraTag;
    return `<tr data-id="${src.id}" class="${androidDep?"android-dep":""}">
      <td><input type="checkbox" class="en" ${src.enabled?"checked":""} ${androidDep?"disabled":""} style="accent-color:var(--accent);width:16px;height:16px"/></td>
      <td style="white:nowrap">
        <label title="把该资源站单独生成一张媒体库卡片" style="display:inline-flex;align-items:center;gap:2px;font-size:11px;cursor:pointer">
          <input type="checkbox" class="sa" ${src.standalone?"checked":""}
           ${(src.enabled&&!(FEAT_DDUO&&src.xsrc))?"":"disabled"} style="width:15px;height:15px;accent-color:var(--accent)"/>库</label>
        <label title="非过滤：独立库内不按标题/备注过滤解说/预告/花絮" style="display:inline-flex;align-items:center;gap:2px;font-size:11px;cursor:pointer;margin-left:4px">
          <input type="checkbox" class="lf" ${src.loose_filter?"checked":""}
           ${(src.enabled&&src.standalone&&!(FEAT_DDUO&&src.xsrc))?"":"disabled"} style="width:15px;height:15px;accent-color:var(--warn)"/>非过滤</label>
        ${FEAT_ADULT?`<label title="18+：该源独立库内为成人内容库，与主库隔离且不进搜索" style="display:inline-flex;align-items:center;gap:2px;font-size:11px;cursor:pointer;margin-left:4px">
          <input type="checkbox" class="ad" ${src.adult?"checked":""}
           ${(src.enabled&&src.standalone&&!(FEAT_DDUO&&src.xsrc))?"":"disabled"} style="width:15px;height:15px;accent-color:var(--warn)"/>18+</label>`:""}
        ${extraCell}
      </td>
      <td><details class="src-detail">
        <summary>${esc(src.name)}${extraTag}${src.builtin?'':'<span class="tag amber">自定义</span>'}${src.standalone?'<span class="tag">媒体库</span>':''}</summary>
        <div class="src-detail-body">
          <div class="meta" title="${esc(src.api)}">${esc(src.api)}</div>
          <div class="hint sm" style="margin:4px 0 0">源 ID：${esc(src.id)} · ${androidDep?"已停用 · 安卓运行时已移除":(src.enabled?"已启用":"已停用")}${src.standalone?" · 独立媒体库":""}</div>
        </div>
      </details></td>
      <td class="st wait" data-st>${androidDep?"不可用":"未测"}</td>
      <td><button class="small" data-test ${androidDep?"disabled":""}>测试</button></td>
      <td><button class="small ghost" data-edit title="编辑名称/订阅链接">${icon("edit")}</button></td>
      <td><button class="del" data-del title="删除">${icon("trash")}</button></td>
    </tr>`;
  }).join("")+hiddenNote;
  $$("#srcRows tr[data-id]").forEach(tr=>{
    const id=tr.dataset.id;
    tr.querySelector(".en").addEventListener("change",()=>toggleEnable(id,tr.querySelector(".en").checked));
    const sa=tr.querySelector(".sa");sa.addEventListener("change",()=>toggleStandalone(id,sa.checked));
    const lf=tr.querySelector(".lf");if(lf)lf.addEventListener("change",()=>toggleLoose(id,lf.checked));
    const ad=tr.querySelector(".ad");if(ad)ad.addEventListener("change",()=>toggleAdult(id,ad.checked,ad));
    tr.querySelector("[data-test]").addEventListener("click",()=>testOne(id,tr));
    tr.querySelector("[data-edit]").addEventListener("click",()=>openSrcEdit(id));
    tr.querySelector("[data-del]").addEventListener("click",()=>delSource(id,srcName(id)));
  });
}
async function refreshSources(){await loadStatus();renderSources();renderQuality();}
function toggleSrcCollapse(){const bar=$("srcCollapseBar");bar.classList.toggle("collapsed");renderSources();}
function toggleBox(id,bar){const el=$(id);if(!el)return;el.classList.toggle("collapsed");if(bar)bar.classList.toggle("collapsed");}
function openSrcEdit(id){
  const s=CFG.sources.find(x=>x.id===id);if(!s)return;
  $("seId").value=id;$("seName").value=s.name||"";$("seApi").value=s.api||"";
  const apiInp=$("seApi"),hint=$("seHint"),isGuard=!!s.guard;
  apiInp.disabled=isGuard||!!s.builtin;
  hint.textContent=isGuard?"该源仅可改显示名称。"
    :(s.builtin?"内置源仅可改显示名称；更换接口请删除后以自定义源重新添加。"
    :"自定义源可改名称与接口地址；改地址后源 ID 会重建，搜索缓存自动清空。");
  $("srcEditMask").classList.add("show");setTimeout(()=>$("seName").focus(),50);
}
function closeSrcEdit(){$("srcEditMask").classList.remove("show");}
document.addEventListener("keydown",e=>{if(e.key==="Escape"){const m=$("srcEditMask");if(m)m.classList.remove("show");}});
async function saveSrcEdit(){
  const id=$("seId").value,name=$("seName").value.trim(),api=$("seApi").value.trim();
  const s=CFG.sources.find(x=>x.id===id);if(!s)return;
  if(!name){toast("名称不能为空","fail");return;}
  if(!api){toast("接口地址不能为空","fail");return;}
  const body={id,name};if(!s.builtin&&!s.guard)body.api=api;
  const r=await jpost("/v/api/ext/source/update",body);
  if(r.code===0){toast("已保存");closeSrcEdit();await loadStatus();renderSources();}
  else toast(r.msg||"保存失败","fail");
}
function srcName(id){const s=CFG.sources.find(x=>x.id===id);return s?s.name:id;}
async function toggleEnable(id,on){
  const target=CFG.sources.find(s=>s.id===id);
  if(target&&(target.runtime_unavailable||target.guard||target.spider_src)){
    toast("安卓运行时已移除，该源不能启用","fail");renderSources();return;
  }
  const sources=CFG.sources.map(s=>({id:s.id,enabled:s.id===id?on:s.enabled}));
  const r=await jpost("/v/api/ext/config",{sources});
  if(r.code===0){CFG.sources.find(x=>x.id===id).enabled=on;
    $("srcCount").textContent=CFG.sources.filter(x=>x.enabled).length+"/"+CFG.sources.length+" 启用";toast(on?"已启用":"已停用");}
  else toast(r.msg||"保存失败","fail");
}
async function toggleStandalone(id,on){
  const r=await jpost("/v/api/ext/source/standalone",{id,standalone:on});
  if(r.code===0){const s=CFG.sources.find(x=>x.id===id);if(s){s.standalone=on;if(!on){s.loose_filter=false;s.adult=false;}}
    renderSources();toast(on?"已生成独立媒体库（后台建库中）":"已取消独立媒体库");}
  else{toast(r.msg||"操作失败","fail");renderSources();}
}
async function toggleLoose(id,on){
  const r=await jpost("/v/api/ext/source/loose-filter",{id,loose_filter:on});
  if(r.code===0){const s=CFG.sources.find(x=>x.id===id);if(s)s.loose_filter=on;renderSources();toast(on?"已开启非过滤":"已恢复严格过滤");}
  else{toast(r.msg||"操作失败","fail");renderSources();}
}
async function toggleAdult(id,on,el){
  const r=await jpost("/v/api/ext/source/adult",{id,adult:on});
  if(r.code===0){const s=CFG.sources.find(x=>x.id===id);if(s)s.adult=on;
    renderSources();toast(on?"已标记为 18+ 独立库（后台建库中）":"已取消 18+ 标记");}
  else{if(el)el.checked=!on;toast(r.msg||"操作失败","fail");renderSources();}
}
function setSt(tr,html,cls){const el=tr.querySelector("[data-st]");el.className="st "+cls;el.innerHTML=html;}
function isAndroidSourceUi(s){return !!(s&&(s.runtime_unavailable||s.guard||s.spider_src
  ||(s.api||"").startsWith("guard://")||(s.api||"").startsWith("csprun://")));}
async function testOne(id,tr){
  const src=CFG.sources.find(s=>s.id===id);
  if(isAndroidSourceUi(src)){setSt(tr,"不可用","bad");tr.querySelector("[data-test]").disabled=true;return;}
  setSt(tr,"测试中…","wait");tr.querySelector("[data-test]").disabled=true;
  try{const r=await jpost("/v/api/ext/source/test",{id});const d=r.data;
    if(d.ok)setSt(tr,`✓ ${d.elapsed_ms}ms · ${d.count}条${d.direct?(' · '+d.direct+'直链'):''}`,"ok");
    else setSt(tr,"✕ "+(d.error||"失败")+(d.elapsed_ms?(" · "+d.elapsed_ms+"ms"):""),"bad");
  }catch(e){setSt(tr,"✕ "+e,"bad");}
  tr.querySelector("[data-test]").disabled=isAndroidSourceUi(src);
}
async function testAll(){
  const bar=$("srcCollapseBar");if(bar&&bar.classList.contains("collapsed")){bar.classList.remove("collapsed");renderSources();}
  toast("正在按源类型测速…");
  $$("#srcRows [data-st]").forEach(el=>{el.className="st wait";el.textContent="等待分派…";});
  try{
    const r=await jpost("/v/api/ext/source/test-all",{});
    if(r.code!==0){toast(r.msg||"测速失败","fail");return;}
    (r.data||[]).forEach(d=>{const tr=$("srcRows").querySelector(`tr[data-id="${d.id}"]`);if(!tr)return;
      if(d.skipped)setSt(tr,esc(d.error||"请使用专用探活"),"wait");
      else if(d.ok)setSt(tr,`✓ ${d.elapsed_ms}ms · ${d.count}条${d.direct?(' · '+d.direct+'直链'):''}`,"ok");
      else setSt(tr,"✕ "+(d.error||"失败"),"bad");});
    toast("测速完成（扩展源已标注专用入口）");
  }catch(e){toast("测速失败："+e,"fail");}
}
let SRC_PROBE_TIMER=null;
async function sourceProbeStart(){
  try{
    await jpost("/v/api/ext/source/probe/start",{concurrency:4});
    $("srcProbeCancelBtn").style.display="";$("srcProbeProgress").style.display="";
    if(SRC_PROBE_TIMER)clearInterval(SRC_PROBE_TIMER);
    SRC_PROBE_TIMER=setInterval(sourceProbePoll,700);await sourceProbePoll();
  }catch(e){toast("启动探活失败："+e.message,"fail");}
}
async function sourceProbePoll(){
  try{
    const r=await jget("/v/api/ext/source/probe/status"),d=r.data||{};
    $("srcProbeProgress").textContent=`探活 ${d.done||0}/${d.total||0} · 可用 ${d.alive_count||0} · ${d.running?"进行中":"已结束"}`;
    (d.results||[]).forEach(x=>{
      const tr=$("srcRows").querySelector(`tr[data-id="${x.id}"]`);if(!tr)return;
      if(x.alive)setSt(tr,`✓ ${x.elapsed_ms||0}ms · ${x.count||0}条 · ${x.hit||"命中"}`,"ok");
      else setSt(tr,"✕ "+(x.error||"失效"),"bad");
    });
    if(!d.running){
      if(SRC_PROBE_TIMER){clearInterval(SRC_PROBE_TIMER);SRC_PROBE_TIMER=null;}
      $("srcProbeCancelBtn").style.display="none";
    }
  }catch(e){/* 单次轮询失败下轮再试，不清空已保留结果 */}
}
async function sourceProbeCancel(){
  await jpost("/v/api/ext/source/probe/cancel",{});
  if(SRC_PROBE_TIMER){clearInterval(SRC_PROBE_TIMER);SRC_PROBE_TIMER=null;}
  $("srcProbeCancelBtn").style.display="none";
  $("srcProbeProgress").textContent="探活已中止，已完成结果保留";
}
async function loadHealth(){
  const box=$("healthRows");if(!box)return;box.innerHTML='<tr><td colspan="6" class="muted">加载中…</td></tr>';
  try{
    const r=await (await fetch("/v/api/ext/source-health")).json();
    const rows=(r.data&&r.data.sources)||[];
    if(!rows.length){box.innerHTML='<tr><td colspan="6" class="muted">还没有数据，正常播放几次后会自动统计。</td></tr>';return;}
    const G=["健康","慢","高失败率","冷却中"];
    const GC=["ok","wait","bad","bad"];
    box.innerHTML=rows.map(s=>{
      const pct=Math.round((s.success_rate||0)*100);
      return `<tr><td>${esc(s.key)}</td><td>${s.samples}</td>
        <td>${pct}%</td><td>${(s.avg_latency||0).toFixed(1)}s</td>
        <td class="st ${GC[s.grade]||''}">${G[s.grade]||""}</td>
        <td><button class="small" data-health-key="${esc(s.key)}">清零</button></td></tr>`;
    }).join("");
    $$("#healthRows [data-health-key]").forEach(btn=>btn.addEventListener("click",()=>resetHealth(btn.dataset.healthKey)));
  }catch(e){box.innerHTML='<tr><td colspan="6" class="muted">读取失败</td></tr>';}
}
async function resetHealth(key){
  await jpost("/v/api/ext/source-health/reset",{key});loadHealth();
}
async function addSource(){
  const name=$("addName").value.trim(),api=$("addApi").value.trim(),standalone=$("addStandalone").checked;
  if(!api){toast("请填写接口地址","fail");return;}
  const r=await jpost("/v/api/ext/source/add",{name,api,standalone});
  if(r.code===0){toast("已添加");$("addName").value="";$("addApi").value="";$("addStandalone").checked=false;
    await refreshSources();const tr=$("srcRows").querySelector(`tr[data-id="${r.data.id}"]`);if(tr&&!standalone)testOne(r.data.id,tr);}
  else toast(r.msg||"添加失败","fail");
}
// ---------- 订阅抓取代理（仅拉订阅与 DRPY 脚本，不影响播放） ----------
function initSubProxy(){
  const p=(CFG&&CFG.subscription_proxy)||"";
  const en=$("subProxyEnable"),inp=$("subProxyUrl"),sb=$("subProxySaveBtn"),cb=$("subProxyClearBtn"),msg=$("subProxyMsg");
  if(!en)return;
  inp.value=p;en.checked=!!p;
  inp.disabled=!en.checked;sb.disabled=!en.checked;cb.disabled=!p;
  msg.textContent=p?"当前经代理拉取订阅资源":"当前直连（未设代理）";
  msg.style.color="";
}
function onSubProxyToggle(){
  const en=$("subProxyEnable"),inp=$("subProxyUrl"),sb=$("subProxySaveBtn");
  inp.disabled=!en.checked;sb.disabled=!en.checked;
  if(en.checked)inp.focus();
}
async function saveSubProxy(test){
  const inp=$("subProxyUrl"),msg=$("subProxyMsg");
  const proxy=inp.value.trim();
  if(!proxy){toast("请填写代理地址，或点清空直连","fail");return;}
  msg.textContent="保存并测试连通性…";msg.style.color="";
  try{
    const r=await jpost("/v/api/ext/subscription-proxy",{proxy});
    if(r.code!==0){msg.textContent="未保存："+(r.msg||"格式错误");msg.style.color="var(--danger)";return;}
    const d=r.data||{};
    if(CFG)CFG.subscription_proxy=d.proxy||proxy;
    if(test){
      msg.textContent=d.test_ok?("✓ 已保存，代理连通（"+(d.test_msg||"")+"），仅作用于订阅资源抓取")
                               :("已保存，但代理测试失败："+(d.test_msg||""));
      msg.style.color=d.test_ok?"var(--ok,#3a9)":"var(--warn,#d59a2b)";
    }else{msg.textContent="已保存";}
    $("subProxyClearBtn").disabled=false;
    toast("代理已保存");
  }catch(e){msg.textContent="请求失败："+String(e);msg.style.color="var(--danger)";}
}
async function clearSubProxy(){
  if(!confirm("清空订阅代理、改为直连？"))return;
  const r=await jpost("/v/api/ext/subscription-proxy",{proxy:""});
  if(r.code===0){if(CFG)CFG.subscription_proxy="";$("subProxyUrl").value="";$("subProxyEnable").checked=false;
    $("subProxyUrl").disabled=true;$("subProxySaveBtn").disabled=true;$("subProxyClearBtn").disabled=true;
    $("subProxyMsg").textContent="已清空，当前直连";$("subProxyMsg").style.color="";toast("已切回直连");}
  else toast(r.msg||"失败","fail");
}
async function loadAdfilter(){
  const box=$("adfStatus"), cb=$("adfEnable");
  try{
    const r=await jget("/v/api/ext/adfilter/status");
    if(r.code!==0){box.textContent="去广告状态读取失败";return;}
    const d=r.data||{};
    if(cb)cb.checked=!!d.enabled;
    const dyn=$("adfDynamic"); if(dyn)dyn.checked=d.dynamic!==false;
    const cr=$("adfCross"); if(cr)cr.checked=!d.cross||d.cross.enabled!==false;
    const hs=$("adfHeadSkip"); if(hs && document.activeElement!==hs)hs.value=Math.max(0,Math.round(+d.head_skip||0));
    let h="";
    if(d.enabled) h+='<span style="color:var(--ok,#3a9)">● 已启用</span>　';
    else h+='<span class="muted">○ 已关闭</span>　';
    h+="已收录订阅规则 <b>"+(d.rule_groups||0)+"</b> 组 / 域名 "+(d.hosts||[]).length
       +" 个 / 规则 "+(d.regex_count||0)+" 条";
    if((d.groups||[]).length){
      h+='<div class="muted sm" style="margin-top:6px">覆盖域名：'
        +d.groups.map(g=>esc((g.name||"")+"("+(g.hosts||[]).join(",")+")")).slice(0,12).join("、")
        +(d.groups.length>12?" 等":"")+'</div>';
    }else{
      h+='<div class="muted sm" style="margin-top:6px">尚无订阅自带规则；仍会通用清理标准广告标记。导入带 rules 的订阅后自动收录。</div>';
    }
    if(d.cross){
      const c=d.cross;
      h+='<div class="muted sm" style="margin-top:6px">跨集指纹：已学习 <b>'+(c.series||0)+'</b> 部剧 / <b>'+(c.ads||0)+'</b> 个广告地址'
        +(c.disabled_series?('（'+c.disabled_series+' 部剧的分片地址不分集，已跳过）'):'')
        +'，本次运行已剥除 <b>'+(c.hits||0)+'</b> 段</div>';
    }
    box.innerHTML=h;
  }catch(e){box.textContent="去广告状态读取失败："+esc(String(e));}
}
async function saveAdfilterHeadSkip(v){
  const n=Math.max(0,Math.min(300,parseInt(v||0,10)||0));
  try{
    const r=await jpost("/v/api/ext/adfilter/toggle",{head_skip:n});
    if(r.code===0){toast(n>0?("播放时跳过片头 "+n+" 秒"):"已关闭片头跳过");loadAdfilter();}
    else toast(r.msg||"保存失败","fail");
  }catch(e){toast(String(e),"fail");}
}
async function toggleAdfilter(on){
  try{
    const r=await jpost("/v/api/ext/adfilter/toggle",{enabled:!!on});
    if(r.code===0){toast(on?"已开启播放去广告":"已关闭播放去广告");loadAdfilter();}
    else{toast(r.msg||"操作失败","fail");}
  }catch(e){toast(String(e),"fail");}
}
async function toggleAdfilterDynamic(on){
  try{
    const r=await jpost("/v/api/ext/adfilter/toggle",{dynamic:!!on});
    if(r.code===0){toast(on?"已开启播放时动态检测":"已关闭动态检测");loadAdfilter();}
    else toast(r.msg||"操作失败","fail");
  }catch(e){toast(String(e),"fail");}
}
async function toggleAdfilterCross(on){
  try{
    const r=await jpost("/v/api/ext/adfilter/toggle",{cross:!!on});
    if(r.code===0){toast(on?"已开启跨集指纹去重":"已关闭跨集指纹去重");loadAdfilter();}
    else toast(r.msg||"操作失败","fail");
  }catch(e){toast(String(e),"fail");}
}
async function resetAdfilterCross(){
  if(!confirm("清空已学习的跨集广告指纹？清空后需要重新看几集才会再次生效。"))return;
  try{
    const r=await jpost("/v/api/ext/adfilter/cross/reset",{});
    if(r.code===0){toast("指纹库已清空");loadAdfilter();}
    else toast(r.msg||"操作失败","fail");
  }catch(e){toast(String(e),"fail");}
}
/* ---------------- 远程 DRPY（JS 爬虫）管理 ---------------- */
async function loadDrpyMgmt(){
  const box=$("drpyMgmt"); if(!box)return;
  let d={};
  try{ d=((await jget("/v/api/ext/drpy/remote"))||{}).data||{}; }
  catch(e){ box.innerHTML='<div class="muted sm">加载失败：'+esc(String(e))+'</div>'; return; }
  const pill=$("nodePill");
  if(pill){ pill.textContent="Node(JS) "+(d.available?"就绪":"不可用"); pill.className="pill"+(d.available?"":" off"); }
  const sites=d.sites||[];
  if(!sites.length){ box.innerHTML='<div class="muted sm">暂无导入的远程 JS 爬虫。</div>'; return; }
  box.innerHTML=sites.map(r=>{
    const key=esc(r.key||"");
    const tag=r.enabled?'<span class="tag">已启用</span>':'<span class="tag warn">未启用</span>';
    const ready=r.script_ready?'':'<span class="tag warn">脚本未就绪</span>';
    return '<div class="subgrp"><div class="subgrp-head">'
      +'<strong>'+esc(r.name||r.key)+'</strong> '+tag+' '+ready
      +'<span class="muted sm">'+key+'</span>'
      +'<span style="margin-left:auto;display:flex;gap:6px;align-items:center">'
      +'<label class="switch-row" style="gap:6px"><input type="checkbox" '
      +(r.enabled?"checked":"")+' onchange="drToggle(this,\''+key+'\')"/>启用</label>'
      +'<button class="small primary" onclick="drRetry(\''+key+'\')">'
      +(r.script_ready?"重新下载":"下载脚本")+'</button>'
      +'<button class="small danger" onclick="drRemove(\''+key+'\')">删除</button>'
      +'</span></div></div>';
  }).join("");
}

async function drToggle(el,key){
  try{
    const r=await jpost("/v/api/ext/drpy/remote-toggle",{key:key,enabled:!!el.checked});
    if(r&&r.code===0){ toast(el.checked?"已启用":"已停用"); await loadDrpyMgmt(); try{await refreshSources();}catch(e){} }
    else toast((r&&r.msg)||"操作失败","fail");
  }catch(e){ toast(String(e),"fail"); }
}

async function drRemove(key){
  if(!confirm("确定删除该远程 JS 源？"))return;
  try{
    const r=await jpost("/v/api/ext/drpy/remote-remove",{key:key});
    if(r&&r.code===0){ toast("已删除"); await loadDrpyMgmt(); try{await refreshSources();}catch(e){} }
    else toast((r&&r.msg)||"删除失败","fail");
  }catch(e){ toast(String(e),"fail"); }
}

async function drRetry(key){
  try{
    const r=await jpost("/v/api/ext/drpy/remote-retry",{key:key});
    if(r&&r.code===0){ toast("脚本下载成功，可启用"); await loadDrpyMgmt(); try{await refreshSources();}catch(e){} }
    else toast((r&&r.msg)||"下载失败","fail");
  }catch(e){ toast(String(e),"fail"); }
}

async function importDrpyFile(input){
  const f=input&&input.files&&input.files[0]; if(!f)return;
  if(f.size>2*1024*1024){ toast("JS 文件不能超过 2MB","fail"); input.value=""; return; }
  const out=$("drpyImportResult");
  try{
    const text=await f.text();
    const name=($("drpyImportName")&&$("drpyImportName").value.trim())||"";
    const r=await jpost("/v/api/ext/drpy/import-file",{text:text,name:name});
    if(r&&r.code===0){
      const d=r.data||{};
      toast((d.added?"已导入 ":"已更新 ")+(d.name||f.name));
      if(out)out.textContent="已导入："+(d.name||f.name);
      await loadDrpyMgmt();
      try{await refreshSources();}catch(e){}
      try{await loadStatus();}catch(e){}
    }else{ toast((r&&r.msg)||"导入失败","fail"); if(out)out.textContent=""; }
  }catch(e){ toast(String(e),"fail"); }
  input.value="";
}

let _drpyProbeTimer=null;
async function drpyProbe(){
  const btn=$("drpyProbeBtn"), bar=$("drpyProbeBar"), box=$("drpyProbeResult");
  if(btn)btn.disabled=true;
  if(bar){ bar.style.display=""; bar.textContent="启动批量探活…"; }
  if(box)box.innerHTML="";
  try{
    const r=await jpost("/v/api/ext/drpy/probe",{keyword:"庆余年"});
    if(!r||r.code!==0){ toast((r&&r.msg)||"探活启动失败","fail"); if(btn)btn.disabled=false; return; }
    if(_drpyProbeTimer)clearInterval(_drpyProbeTimer);
    _drpyProbeTimer=setInterval(async()=>{
      try{
        const s=await jget("/v/api/ext/drpy/probe");
        if(!s||s.code!==0)return;
        const d=s.data||{};
        const pct=d.total?Math.round((d.done||0)*100/d.total):0;
        if(bar)bar.textContent="探活中 "+pct+"%（"+(d.done||0)+"/"+(d.total||0)+"）存活 "+(d.alive_count||0);
        if(!d.running){
          clearInterval(_drpyProbeTimer); _drpyProbeTimer=null;
          if(btn)btn.disabled=false;
          if(bar)bar.textContent="探活完成：存活 "+(d.alive_count||0)+" / "+((d.results||[]).length);
          renderDrpyProbe(d.results||[]);
        }
      }catch(e){}
    },1000);
  }catch(e){ toast(String(e),"fail"); if(btn)btn.disabled=false; }
}

function renderDrpyProbe(rows){
  const box=$("drpyProbeResult"); if(!box)return;
  if(!rows.length){ box.innerHTML='<div class="muted sm">无已导入的 JS 源。</div>'; return; }
  box.innerHTML=rows.map(r=>{
    const alive=r.alive?'<span class="tag">存活</span>':'<span class="tag warn">失效</span>';
    const extra=r.alive
      ? '分类/结果 '+(r.home_classes||0)+'/'+(r.search_count||0)+' · '+(r.elapsed_ms||0)+'ms'
      : esc(String(r.error||"无数据"));
    return '<div class="subgrp"><div class="subgrp-head">'+alive+' <strong>'+esc(r.name||r.key||"")+'</strong>'
      +'<span class="muted sm">'+esc(r.key||"")+'</span>'
      +'<span class="muted sm" style="margin-left:auto">'+extra+'</span></div></div>';
  }).join("");
}

async function importSubscription(kind){
  const standalone=$("subStandalone").checked;
  const payload={standalone:standalone};
  payload.refresh_days=parseInt(($("subRefreshDays")?.value||"1"),10)||0;
  if(kind==="url"){payload.url=$("subUrl").value.trim();if(!payload.url){toast("请填写订阅 URL","fail");return;}}
  else{payload.text=$("subText").value.trim();if(!payload.text){toast("请粘贴配置 JSON","fail");return;}}
  const out=$("subResult");out.innerHTML='<div class="muted sm">正在解析订阅并探测源，请稍候…</div>';
  try{
    const r=await jpost("/v/api/ext/source/import-subscription",payload);
    if(r.code!==0){out.innerHTML='<div class="hint" style="color:var(--danger)">导入失败：'+esc(r.msg||"")+'</div>';return;}
    renderSubResult(r.data||{});
    toast("导入完成");
    try{loadAdfilter();}catch(e){}
    try{await refreshSources();}catch(e){}
    try{await loadDrpyMgmt();}catch(e){}
  }catch(e){out.innerHTML='<div class="hint" style="color:var(--danger)">导入出错：'+esc(String(e))+'</div>';}
}
function renderAndroidSubGroup(icon,title,rep){
  if(!rep)return "";
  const items=rep.items||[];
  if(!items.length&&!rep.error)return "";
  let h='<details class="subgrp android-dep"><summary class="subgrp-t" style="cursor:pointer">'
    +icon+' '+title+'　'+items.length+' 个 <span class="tag off">主线无安卓 · 不导入</span></summary>';
  if(rep.error)h+='<div class="hint" style="color:var(--danger)">'+esc(rep.error)+'</div>';
  else h+='<div class="muted sm" style="padding:4px 2px">这些源仅作识别报告，未写入源列表，不计入可用数量；CMS/T4/DRPY 仍按正常流程导入。</div>';
  items.slice(0,60).forEach(it=>{
    h+='<div class="subrow android-dep"><span>'+esc(it.name||it.key)+'</span><span class="tag off">未导入</span></div>';
  });
  if(items.length>60)h+='<div class="muted sm" style="padding:4px 2px">其余 '+(items.length-60)+' 个同类源同样未导入。</div>';
  return h+'</details>';
}
function renderSubResult(d){
  const cms=d.cms||{},skips=d.skipped_detail||[];
  let h="";
  // 汇总：新增 CMS/T4 与 DRPY 当前就绪分开计数，避免把旧更新项误称“新增”。
  const cmsOk=cms.added||0, t4=d.t4||{}, t4Ok=t4.added||0, dr=d.drpy||{};
  const drOk=(dr.items||[]).filter(x=>x.enabled).length;
  const androidN=((d.guard&&d.guard.items)||[]).length+((d.csp&&d.csp.items)||[]).length;
  h+='<div style="margin:8px 0;font-weight:600">共扫描 '+(d.scanned||0)+' 个站点'
    +(d.subscriptions?('（含 '+d.subscriptions+' 个子订阅）'):'')+'，CMS/T4 新增 <b style="color:var(--ok,#3a9)">'+(cmsOk+t4Ok)+'</b> 个，DRPY 当前就绪 <b style="color:var(--ok,#3a9)">'+drOk+'</b> 个。'
    +(androidN?'<span class="muted" style="font-weight:400">另有 '+androidN+' 个安卓依赖源未导入。</span>':'')+'</div>';
  // 苹果CMS
  if(cms.candidates||cms.added||cms.duplicate){
    h+='<div class="subgrp"><div class="subgrp-t">苹果CMS影视站　新增 '+cmsOk+' · 已存在 '+(cms.duplicate||0)+'</div>';
    (cms.added_names||[]).forEach(n=>{h+='<div class="subrow ok"><span>＋ '+esc(n)+'</span><span class="tag">已启用</span></div>';});
    h+='</div>';
  }
  // T4 选片源
  if(t4.candidates||t4.added||t4.duplicate){
    h+='<div class="subgrp"><div class="subgrp-t">T4 选片源　新增 '+t4Ok+' · 已存在 '+(t4.duplicate||0)+'</div>';
    (t4.added_names||[]).forEach(n=>{h+='<div class="subrow ok"><span>＋ '+esc(n)+'</span><span class="tag">已启用</span></div>';});
    h+='</div>';
  }
  // 远程 DRPY
  if(dr && dr.skipped_build){
    h+='<div class="hint" style="margin:10px 0">订阅中含远程 JS 爬虫，但当前为公开构建（无 Node 运行时），已跳过。</div>';
  } else if(dr && (dr.items||[]).length){
    h+='<div class="subgrp"><div class="subgrp-t">远程 JS 爬虫（DRPY）　就绪并启用 '+drOk+' / '+dr.items.length+'</div>';
    dr.items.forEach(it=>{
      const state=it.enabled?'<span class="tag">已启用</span>'
        :'<span class="tag warn">脚本未就绪</span>';
      h+='<div class="subrow"><span>'+esc(it.name||it.key)+'</span>'+state+'</div>';
    });
    h+='<div class="muted sm" style="padding:4px 2px">脚本若 401/下载失败，可在下方「已导入的远程 JS 爬虫」处重试。</div></div>';
  }
  if(dr && dr.error){h+='<div class="hint" style="color:var(--danger)">远程JS导入失败：'+esc(dr.error)+'</div>';}
  h+=renderAndroidSubGroup('','Guard 加固源',d.guard);
  h+=renderAndroidSubGroup('','普通 csp_ 爬虫',d.csp);
  // 跳过
  if(skips.length){
    h+='<details class="subgrp" style="margin-top:8px"><summary class="subgrp-t" style="cursor:pointer">跳过 '+ (d.skipped||skips.length) +' 个（网盘/直播/无法识别/探测失败）</summary>';
    const by={};skips.forEach(s=>{const r=s.reason||"其他";(by[r]=by[r]||[]).push(s.name);});
    Object.keys(by).forEach(r=>{h+='<div class="subrow muted"><span>'+esc(by[r].slice(0,10).join("、"))+(by[r].length>10?" 等":"")+'</span><span class="tag">'+esc(r)+'</span></div>';});
    h+='</details>';
  }
  $("subResult").innerHTML=h;
}
// ---------- 已导入普通爬虫源管理 ----------
async function delSource(id,name){
  if(!confirm("确定删除资源站「"+name+"」？"))return;
  const r=await jpost("/v/api/ext/source/delete",{id});
  if(r.code===0){toast("已删除");await refreshSources();}else toast(r.msg||"删除失败","fail");
}
async function restoreBuiltin(){
  const r=await jpost("/v/api/ext/source/restore",{});
  if(r.code===0){toast("已恢复内置源");await refreshSources();}else toast("失败","fail");
}

/* ---------- CMS 源导入 / 导出 ---------- */
async function exportCmsSources(){
  try{
    const r=await jget("/v/api/ext/source/export"),list=(r.data&&r.data.sources)||[];
    if(!list.length){toast("当前没有可导出的 CMS 源","fail");return;}
    const blob=new Blob([JSON.stringify(r.data,null,2)],{type:"application/json"});
    const a=document.createElement("a");a.href=URL.createObjectURL(blob);
    a.download="fnmedia-cms-sources.json";document.body.appendChild(a);a.click();
    setTimeout(()=>{URL.revokeObjectURL(a.href);a.remove();},1000);
    toast("已导出 "+list.length+" 个 CMS 源");
  }catch(e){toast("导出失败："+e.message,"fail");}
}
async function importCmsFile(input){
  const f=input.files&&input.files[0];if(!f)return;
  try{
    const text=await f.text();let data;
    try{data=JSON.parse(text);}catch(_){toast("文件不是合法 JSON","fail");input.value="";return;}
    const body=Array.isArray(data)?{sources:data}:data;
    const r=await jpost("/v/api/ext/source/import-file",body);
    if(r.code===0){const d=r.data||{};
      toast(`导入完成：新增 ${d.added}，已存在跳过 ${d.skipped}，忽略非CMS ${d.ignored_noncms}`);
      await loadStatus();renderSources();
    }else toast(r.msg||"导入失败","fail");
  }catch(e){toast("导入失败："+e.message,"fail");}
  finally{input.value="";}
}

/* ---------- 搜索设置 / 噪音词 / 缓存 ---------- */
async function loadCacheStatus(){
  const box=$("cacheGrid");if(!box)return;
  try{
    const r=await jget("/v/api/ext/cache"),d=r.data||{};
    const fmtB=n=>n>=1048576?(n/1048576).toFixed(2)+" MB":(n>=1024?(n/1024).toFixed(1)+" KB":n+" B");
    const items=[
      ["titles","在线资源缓存",d.titles&&(fmtB(d.titles.bytes)+" · "+d.titles.entries+" 条"),"清后将重启服务"],
      ["charts","热门榜单缓存",d.charts&&fmtB(d.charts.bytes),"后台自动重抓"],
      ["catalog","海量库分类/分页",d.catalog&&(d.catalog.routes+" 路由 · "+d.catalog.pages+" 分页"),"下次浏览重建"],
      ["search","搜索结果内存缓存",d.search&&(d.search.entries+" 条"),"即时清空不重启"],
      ["health","源健康画像",d.health&&(d.health.entries+" 源"),"清空后重新画像"],
    ];
    box.innerHTML=items.map(([k,label,val,note])=>`<div class="cache-item">
      <div class="cn">${label}</div><div class="cv">${val||"-"}<br><span style="opacity:.7">${note}</span></div>
      <button class="small danger" style="width:100%" onclick="clearCaches(['${k}'])">清除</button></div>`).join("");
  }catch(e){box.innerHTML='<div class="muted sm">读取失败</div>';}
}
async function clearCaches(targets){
  const labels={titles:"在线资源缓存（会重启服务）",charts:"热门榜单",catalog:"海量库",search:"搜索缓存",health:"源健康画像"};
  const names=targets.map(t=>labels[t]||t).join("、");
  if(!confirm("确定清除："+names+" ？"))return;
  const r=await jpost("/v/api/ext/cache/clear",{targets});
  if(r.code===0){toast(r.msg||"已清除");
    if((r.data||{}).restart)setTimeout(()=>location.reload(),1800);
    else setTimeout(loadCacheStatus,600);
  }else toast(r.msg||"清除失败","fail");
}
function renderKw(){
  const n=$("kwN"),box=$("kwChips");
  if(n)n.textContent="（共 "+KWS.length+" 个）";
  if(!box)return;
  box.innerHTML=KWS.map((k,i)=>`<span class="chip">${esc(k)}<b data-i="${i}" title="删除">×</b></span>`).join("");
  box.querySelectorAll("b").forEach(b=>b.onclick=(e)=>{e.preventDefault();e.stopPropagation();KWS.splice(+b.dataset.i,1);saveKw();});
}
async function saveKw(){
  const r=await jpost("/v/api/ext/junk-keywords",{keywords:KWS});
  if(r.code===0){KWS=r.data.junk_keywords;CFG.junk_keywords=KWS.slice();renderKw();toast("关键词已保存");}
  else toast(r.msg||"保存失败","fail");
}
async function addKw(){
  const v=$("kwAdd").value.trim();if(!v)return;
  v.split(/[,，、\s]+/).filter(Boolean).forEach(k=>{if(!KWS.includes(k))KWS.push(k);});
  $("kwAdd").value="";await saveKw();
}
function toggleKwEdit(){const box=$("kwEdit");const show=box.style.display==="none";
  box.style.display=show?"block":"none";if(show)$("kwArea").value=KWS.join("\n");}
async function applyKwText(){
  KWS=$("kwArea").value.split(/[,，、\n\r;；\s]+/).map(s=>s.trim()).filter(Boolean).filter((k,i,a)=>a.indexOf(k)===i);
  $("kwEdit").style.display="none";await saveKw();
}
async function resetKw(){
  if(!confirm("恢复为默认关键词列表？"))return;
  const r=await jpost("/v/api/ext/junk-keywords",{reset:true});
  if(r.code===0){KWS=r.data.junk_keywords;CFG.junk_keywords=KWS.slice();renderKw();$("kwEdit").style.display="none";toast("已恢复默认");}
  else toast("失败","fail");
}
async function saveCfg(){
  const g=(id,p)=>{const el=document.getElementById(id);return el?el[p]:undefined;};
  const body={max_per_keyword:parseInt(g("maxn","value"))||12,
    filter_junk:g("junk","checked")!==false,
    online_first:g("onlineFirst","checked")!==false,
    junk_keywords:KWS.slice()};
  const r=await jpost("/v/api/ext/config",body);
  if(r.code===0){toast("已保存");Object.assign(CFG,body);}else toast("保存失败 "+r.msg,"fail");
}
async function saveLines(){
  const body={line_fastest:$("lineFastest").checked,
    line_fastest_max:Math.max(2,Math.min(12,parseInt($("fastestMax").value)||6)),
    line_fastest_timeout:Math.max(1,Math.min(10,parseFloat($("fastestTimeout").value)||4)),
    line_autofail:$("lineAutofail").checked,
    direct_play_enabled:$("directPlay").checked};
  const r=await jpost("/v/api/ext/config",body);
  if(r.code===0){toast("已保存");Object.assign(CFG,body);}else toast("保存失败 "+r.msg,"fail");
}
async function loadOnline(){
  const kw=$("kw").value.trim();
  const r=await jget("/v/api/ext/online?limit=500"+(kw?("&q="+encodeURIComponent(kw)):""));
  const list=r.data||[];$("cacheN").textContent=list.length;
  const tb=$("rows");
  if(!list.length){tb.innerHTML='<tr><td colspan="3" class="muted">暂无，先去飞牛搜索任意中文片名</td></tr>';return;}
  tb.innerHTML=list.map(x=>`<tr><td><div style="font-weight:500">${esc(x.title)}</div>
    <div class="meta">${esc(x.year||"")} ${esc(x.area||"")} · ${esc(x.remarks||"")}</div></td>
    <td>${esc(x.provider)}</td><td>${x.episodes}</td></tr>`).join("");
}


/* ---------- 资源站取源代理（搜索/分类/测速，视频流仍直连） ---------- */
function initSrcProxy(){
  const p=(CFG&&CFG.source_proxy)||"";
  const en=$("srcProxyEnable"),inp=$("srcProxyUrl"),sb=$("srcProxySaveBtn"),cb=$("srcProxyClearBtn"),msg=$("srcProxyMsg");
  if(!en)return;
  inp.value=p;en.checked=!!p;inp.disabled=!en.checked;sb.disabled=!en.checked;cb.disabled=!p;
  msg.textContent=p?"取源请求按下方模式决定是否经代理，视频流仍直连":"当前未设代理（全部直连）";
  msg.style.color="";renderSrcProxyMode();
}
const SRC_MODE_HINT={
  auto:"智能：默认直连；只有直连失败的资源站自动切代理，其它站保持直连。",
  on:"始终走代理：所有资源站搜索/分类/测速/解析都经代理，视频流仍直连。",
  off:"全部直连：忽略已配置的代理地址。"
};
function renderSrcProxyMode(){
  const mode=(CFG&&CFG.source_proxy_mode)||"auto",seg=$("srcProxyMode"),hint=$("srcProxyModeHint");
  if(!seg)return;
  seg.querySelectorAll("button").forEach(b=>b.classList.toggle("active",b.dataset.mode===mode));
  if(hint)hint.textContent=SRC_MODE_HINT[mode]||SRC_MODE_HINT.auto;
}
async function setSrcProxyMode(mode){
  const proxy=$("srcProxyUrl").value.trim();
  if(mode!=="off"&&proxy&&proxy!==((CFG&&CFG.source_proxy)||""))await saveSrcProxy(false);
  const r=await jpost("/v/api/ext/source-proxy",{proxy:(CFG&&CFG.source_proxy)||"",mode});
  if(r.code===0){CFG.source_proxy_mode=(r.data&&r.data.mode)||mode;renderSrcProxyMode();
    toast({auto:"已切换为智能模式",on:"已切换为始终走代理",off:"已切换为全部直连"}[mode]);
  }else toast(r.msg||"切换失败","fail");
}
function onSrcProxyToggle(){
  const en=$("srcProxyEnable"),inp=$("srcProxyUrl"),sb=$("srcProxySaveBtn");
  inp.disabled=!en.checked;sb.disabled=!en.checked;if(en.checked)inp.focus();
}
async function saveSrcProxy(test){
  const inp=$("srcProxyUrl"),msg=$("srcProxyMsg"),proxy=inp.value.trim();
  if(!proxy){toast("请填写代理地址，或点清空直连","fail");return;}
  msg.textContent="保存并测试资源站连通性…";msg.style.color="";
  try{
    const mode=(CFG&&CFG.source_proxy_mode)||"auto";
    const r=await jpost("/v/api/ext/source-proxy",{proxy,mode});
    if(r.code!==0){msg.textContent="未保存："+(r.msg||"格式错误");msg.style.color="var(--err)";return;}
    CFG.source_proxy=proxy;CFG.source_proxy_mode=(r.data&&r.data.mode)||mode;renderSrcProxyMode();
    const d=r.data||{};
    if(test){msg.textContent=d.test_ok?("✓ 已保存，经代理测速成功（"+(d.test_msg||"")+"）")
      :("已保存，但经代理测速失败："+(d.test_msg||"可稍后在资源站页测速"));
      msg.style.color=d.test_ok?"var(--ok)":"var(--warn)";
    }else msg.textContent="已保存";
    $("srcProxyClearBtn").disabled=false;toast("源代理已保存");
  }catch(e){msg.textContent="请求失败："+String(e);msg.style.color="var(--err)";}
}
async function clearSrcProxy(){
  if(!confirm("清空资源站代理地址并全部直连？"))return;
  const r=await jpost("/v/api/ext/source-proxy",{proxy:"",mode:"off"});
  if(r.code===0){CFG.source_proxy="";CFG.source_proxy_mode="off";
    $("srcProxyUrl").value="";$("srcProxyEnable").checked=false;
    $("srcProxyUrl").disabled=true;$("srcProxySaveBtn").disabled=true;$("srcProxyClearBtn").disabled=true;
    renderSrcProxyMode();$("srcProxyMsg").textContent="已清空，当前直连";toast("已清空代理");
  }else toast(r.msg||"失败","fail");
}

/* ---------- 初始化 ---------- */
async function loadStatus(){
  STATUS=await jget("/v/api/ext/status");
  CFG=STATUS.config;
  PRIO=STATUS.source_priority||{};
  if($("takeoverEnabled")&&!$("takeoverEnabled").disabled)
    $("takeoverEnabled").checked=STATUS.takeover_active!==false;
  try{renderHongguo();}catch(e){}
}
async function init(){
  // 各初始化步骤独立容错：单个模块/元素缺失或接口异常只在控制台记录，
  // 不再让整个 init reject 导致管理页黑屏（重启窗口/精简构建尤其容易触发）。
  const safe=async(fn)=>{try{await fn();}catch(e){console.error(e);}};
  try{await loadStatus();}catch(e){console.error("loadStatus",e);}
  if(!CFG){
    const gs=$("globalState");if(gs){gs.textContent="状态接口未就绪，正在重试…";gs.className="dot bad";}
    setTimeout(()=>location.reload(),1500);return;
  }
  try{
    KWS=Array.isArray(CFG.junk_keywords)?CFG.junk_keywords.slice():[];
    const _set=(id,prop,val)=>{const el=document.getElementById(id);if(el)el[prop]=val;};
    _set("maxn","value",CFG.max_per_keyword);
    _set("junk","checked",CFG.filter_junk);
    _set("onlineFirst","checked",CFG.online_first!==false);
    _set("lineFastest","checked",CFG.line_fastest!==false);
    _set("lineAutofail","checked",CFG.line_autofail!==false);
    _set("directPlay","checked",CFG.direct_play_enabled===true);
    _set("fastestMax","value",CFG.line_fastest_max||6);
    _set("fastestTimeout","value",CFG.line_fastest_timeout||4);
    renderKw();
  }catch(e){console.error("search form",e);}
  safe(renderSources);safe(initSrcProxy);safe(loadCacheStatus);
  try{
    const gs=$("globalState");if(gs){gs.textContent="服务运行正常";gs.className="dot ok";}if($("globalCache"))$("globalCache").textContent="v"+(STATUS.version||"—")+(STATUS.cached_titles?" · 已缓存 "+STATUS.cached_titles+" 条":"");
    const ed=$("aboutEdition");if(ed)ed.textContent="v"+(STATUS.version||"—")+" · 在飞牛原生搜索与媒体库中注入在线影视";
    const tbn=document.getElementById("tbNode");if(tbn)tbn.textContent=location.host||"—";
    const tbv=document.getElementById("tbVer");if(tbv)tbv.textContent="v"+(STATUS.version||"—");
    const tbs=document.getElementById("tbState");if(tbs){tbs.textContent="ONLINE";tbs.className="ok";}
  }catch(e){console.error("status bar",e);}
  safe(loadOnline);
  safe(renderOverview);
  safe(loadWhoami);
  safe(startLivePoll);
}
const _bindOn=(id,ev,fn)=>{const el=document.getElementById(id);if(el)el.addEventListener(ev,fn);};
_bindOn("liveClear","click",async e=>{e.preventDefault();
  try{await fetch("/v/api/ext/live/clear",{method:"POST"});await loadLive();toast("已清空实时记录");}catch(_){}});
_bindOn("liveCopy","click",e=>{e.preventDefault();copyDiagnosis();});
_bindOn("kwAdd","keydown",e=>{if(e.key==="Enter"){e.preventDefault();addKw();}});
_bindOn("kw","input",()=>{clearTimeout(window._t);window._t=setTimeout(loadOnline,250);});
init().catch(e=>{const gs=$("globalState");if(gs){gs.textContent="未接管/接口不可用";gs.className="dot bad";}console.error(e);
  const tbn=document.getElementById("tbNode");if(tbn)tbn.textContent=location.host||"—";
  const tbs=document.getElementById("tbState");if(tbs){tbs.textContent="OFFLINE";tbs.className="wait";}});

/* ===== 运行概览复刻层 v2：渲染覆盖（不改动上方原函数定义，同名声明确覆盖） ===== */
function ovEl(id){return document.getElementById(id);}
function ovSet(id,v){var el=ovEl(id);if(el)el.textContent=v;}
function ovRows(rows){
  return rows.map(function(r){
    return '<div class="ov-row"><span>'+esc(r[0])+'</span><strong>'+esc(String(r[1]))+'</strong></div>';
  }).join("");
}

async function loadWhoami(){
  try{
    var r=await jget("/v/api/ext/whoami");var d=r.data||{};
    var kindMap={tv:"TV / 电视盒子",android:"Android 手机 / 平板",ios:"iPhone / iPad",web:"Web 浏览器",unknown:"未识别设备"};
    var ua=d.ua||"",os="未知系统";
    if(/Windows NT 10/.test(ua))os="Windows 11";
    else if(/Windows NT/.test(ua))os="Windows";
    else if(/Mac OS X|Macintosh/.test(ua))os="macOS";
    else if(/Android/.test(ua))os="Android";
    else if(/iPhone|iPad|iPod/.test(ua))os="iOS";
    else if(/Linux/.test(ua))os="Linux";
    ovSet("ovClientKind",d.label||"—");
    ovSet("ovDevType",d.label||kindMap[d.kind]||"未知设备");
    ovSet("ovDevOs",os);
    ovSet("ovDevModel",(d.is_mobile?"移动端":"Desktop"));
    ovSet("ovClientUa",ua||"—");
  }catch(e){
    ovSet("ovClientKind","—");ovSet("ovDevType","识别失败");ovSet("ovDevOs",String(e.message||e));ovSet("ovClientUa","—");
  }
}

async function loadLive(){
  if(!ovEl("liveDevices"))return;
  var d;
  try{d=(await jget("/v/api/ext/live")).data||{devices:[]};}
  catch(e){ovSet("liveState","连接失败");var pp=ovEl("livePulse");if(pp)pp.className="dot bad";return;}
  ovSet("liveState","实时");var p2=ovEl("livePulse");if(p2)p2.className="dot ok";
  var now=new Date();
  ovSet("ovUpdated","更新于 "+String(now.getHours()).padStart(2,"0")+":"+String(now.getMinutes()).padStart(2,"0")+":"+String(now.getSeconds()).padStart(2,"0"));
  LIVE_NOW=d.now||Date.now()/1000;
  var devs=d.devices||[],summary=ovEl("liveSummary");
  var reqN=devs.reduce(function(n,dv){return n+(dv.reqs||0);},0);
  var errN=devs.reduce(function(n,dv){return n+(dv.errors||0);},0);
  /* 请求来源聚合 */
  var srcBox=ovEl("ovSources");
  if(srcBox){
    var g=[["移动端",0],["Web 端",0],["其它",0]];
    devs.forEach(function(dv){
      var n=dv.reqs||0;
      if(dv.kind==="android"||dv.kind==="ios")g[0][1]+=n;
      else if(dv.kind==="web")g[1][1]+=n;
      else g[2][1]+=n;
    });
    srcBox.innerHTML=ovRows(g);
  }
  if(!devs.length){
    ovEl("liveDevices").innerHTML=ovRows([["设备","—"],["来源","—"],["线路","—"]]);
    if(summary)summary.innerHTML="<b>诊断结论：</b>最近 30 分钟内暂无播放活动，无注入会话与回退记录。";
    var dd0=ovEl("ovLiveDetail");if(dd0)dd0.innerHTML="";
    renderDiagnosis(devs);return;
  }
  var focus=devs.find(function(dv){return dv.session;})||devs[0],sess=focus.session||null;
  var latest=(focus.events||[])[0]||{},stage=(sess&&sess.stage)||latest.stage||"play";
  var title=(sess&&sess.title)||latest.title||"在线播放",latestStatus=latest.status||"—";
  ovEl("liveDevices").innerHTML=ovRows([
    ["设备",(focus.label||focus.kind||"设备")+(sess?" · 当前播放":" · 最近活动")],
    ["来源","【在线】"+liveOrigin(latest.origin||"local")],
    ["线路",(LIVE_STAGE[stage]||stage||"—")+(sess?" · 播放中":" · 最近活动")]
  ]);
  if(summary){
    var tail=errN?("最近出现 "+errN+" 次异常请求，详见下方归因。"):"未发生线路回退与异常响应。";
    summary.innerHTML="<b>诊断结论：</b>当前会话由"+liveOrigin(latest.origin||"local")+"路径注入，近 30 分钟累计 "+reqN+" 次请求、"+errN+" 次错误，"+tail;
  }
  var stages=[["library","媒体库"],["detail","详情"],["streams","线路"],["play","起播"],["seg","分片"]];
  var stageIndex=function(st){return ["seg","media","hls","direct"].indexOf(st)>=0?4:(st==="play"?3:(st==="streams"?2:(["detail","season","episode","favorite","history"].indexOf(st)>=0?1:0)));};
  var current=stageIndex(stage);
  var chain=stages.map(function(s,i){
    return '<div class="chain-step '+(i<current?"done":(i===current?"current":""))+'"><span class="chain-dot"></span>'+s[1]+'</div>';
  }).join("");
  var statusClass=Number(latestStatus)>=400?"bad":"ok";
  var nowHtml='<div class="now-playing"><div class="now-top"><div><div class="now-label">'+(sess?"当前播放":"最近活动")+'</div><h3 class="now-title">'+esc(title)+'</h3>'
    +'<div class="now-meta">'+esc(focus.label||focus.kind||"设备")+' · '+liveOrigin(latest.origin||"local")+' · '+(LIVE_STAGE[stage]||stage)+(sess&&sess.error?" · 播放异常":"")+'</div></div>'
    +'<div class="response"><strong class="status-code '+statusClass+'">'+esc(latestStatus)+'</strong><span>最近响应</span></div></div>'
    +'<div class="playback-chain" aria-label="当前播放链路">'+chain+'</div></div>';
  var events=devs.flatMap(function(dv){return (dv.events||[]).map(function(e){return Object.assign({},e,{device:dv.label||dv.kind||"设备"});});})
    .sort(function(a,b){return (b.t||0)-(a.t||0);}).slice(0,6);
  var rows=events.map(function(e){
    var bad=Number(e.status)>=400;
    return '<tr><td class="status-code '+(bad?"bad":"ok")+'">'+esc(e.status||"—")+'</td><td>'+liveOrigin(e.origin)+'</td><td>'+(LIVE_STAGE[e.stage]||esc(e.stage||"—"))+'</td>'
      +'<td class="content-cell">'+esc(e.title||"在线播放")+'<span class="event-device">'+esc(e.device)+'</span></td><td>'+ago(LIVE_NOW-(e.t||LIVE_NOW))+'</td></tr>';
  }).join("");
  var table='<table class="activity-table" aria-label="最近播放请求"><thead><tr><th>状态</th><th>来源</th><th>环节</th><th>内容</th><th>时间</th></tr></thead><tbody>'+(rows||'<tr><td colspan="5" class="muted">暂无请求记录</td></tr>')+'</tbody></table>';
  var details=devs.map(function(dv){
    return '<div class="device-detail"><strong>'+esc(dv.label||dv.kind||"设备")+'</strong> · '+esc(dv.ip||"未知地址")+' · '+(dv.reqs||0)+' 次请求 · '+(dv.errors||0)+' 次错误<div class="ua-detail">'+esc(dv.ua||"未知 UA")+'</div></div>';
  }).join("");
  var box=ovEl("ovLiveDetail");
  if(box)box.innerHTML='<details class="ov-details" open><summary>详细活动记录（'+devs.length+' 台设备 · '+reqN+' 次请求）</summary>'+nowHtml+table+'<details class="device-details"><summary>设备与 UA 详情</summary>'+details+'</details></details>';
  renderDiagnosis(devs);
  var dia=ovEl("liveDiagnosis");
  if(box&&dia&&dia.innerHTML)box.innerHTML+='<div class="ov-diag-attr">'+dia.innerHTML+'</div>';
}

/* ---------- 接管状态：badge / 上次切换 / 日志 ---------- */
function ovShiftKey(){return "fnm_takeover_shift";}
function ovReadShift(){
  try{return JSON.parse(localStorage.getItem(ovShiftKey())||"null");}catch(e){return null;}
}
function ovWriteShift(on){
  var list=[];try{list=JSON.parse(localStorage.getItem("fnm_takeover_log")||"[]");}catch(e){list=[];}
  var rec={t:Date.now(),on:!!on};
  try{localStorage.setItem(ovShiftKey(),JSON.stringify(rec));}catch(e){}
  list.unshift(rec);list=list.slice(0,20);
  try{localStorage.setItem("fnm_takeover_log",JSON.stringify(list));}catch(e){}
  ovRenderTakeoverLast();
}
function ovFmt(ts){
  var d=new Date(ts),p=function(n){return String(n).padStart(2,"0");};
  return p(d.getMonth()+1)+"-"+p(d.getDate())+" "+p(d.getHours())+":"+p(d.getMinutes());
}
function ovRenderTakeoverLast(){
  var rec=ovReadShift(),el=ovEl("takeoverLast");
  if(el)el.textContent="上次切换："+(rec?ovFmt(rec.t):"—");
  var box=ovEl("takeoverEnabled"),badge=ovEl("takeoverBadge");
  if(box&&badge){
    if(box.checked){badge.textContent="已接管";badge.className="ov-badge";}
    else{badge.textContent="已关闭";badge.className="ov-badge off";}
  }
  var dst=ovEl("dbStatusText"),ddot=ovEl("dbStatusDot"),dnote=document.querySelector(".db-orbit-note");
  if(dst&&box){
    dst.textContent=box.checked?"接管中":"已关闭";
    if(ddot)ddot.style.background=box.checked?"#3fe3b3":"#ff7b8c";
    if(dnote)dnote.textContent=box.checked?"插件接管层运行正常":"插件接管已关闭";
  }
}
function ovShowTakeoverLog(){
  var hint=ovEl("takeoverHint");if(!hint)return;
  if(hint.dataset.open==="1"){hint.innerHTML="";hint.dataset.open="0";return;}
  var list=[];try{list=JSON.parse(localStorage.getItem("fnm_takeover_log")||"[]");}catch(e){list=[];}
  if(!list.length){
    hint.innerHTML='<span>本机暂无接管切换记录。关闭接管会立即写入本地日志。</span>';
  }else{
    hint.innerHTML='<span>最近接管切换（仅保存在当前浏览器）</span><ul>'+list.map(function(r){
      return '<li>'+ovFmt(r.t)+' · '+(r.on?"开启接管":"关闭接管")+'</li>';
    }).join("")+'</ul>';
  }
  hint.dataset.open="1";
}

/* ---------- 视图交互绑定 ---------- */
(function(){
  var rf=ovEl("ovRefresh");
  if(rf)rf.addEventListener("click",function(){
    try{loadWhoami();}catch(e){}
    try{loadLive();}catch(e){}
    try{toast("已刷新状态");}catch(e){}
  });
  var gh=ovEl("ovGotoHongguo");
  if(gh)gh.addEventListener("click",function(){try{switchPage("hongguo");}catch(e){}});
  var lg=ovEl("takeoverLogLink");
  if(lg)lg.addEventListener("click",function(e){e.preventDefault();ovShowTakeoverLog();});
  var lt=ovEl("ovLiveToggle");
  if(lt)lt.addEventListener("click",function(){
    var b=ovEl("ovLiveDetail");if(!b)return;
    b.style.display=(b.style.display==="none"||!b.style.display)?"":"none";
  });
  var tk=ovEl("takeoverEnabled");
  if(tk)tk.addEventListener("change",function(){ovWriteShift(tk.checked);});
  ovRenderTakeoverLast();
})();


/* ===== 红果页复刻：外观与状态同步（跟随设计稿 chips / 分段 / 徽标） ===== */
(function(){
  var LABEL={ "1080p":"1080P", "720p":"720P", "540p":"540P", "h264":"H.264" };
  function byId(id){ return document.getElementById(id); }
  function syncQuality(){
    var sel=byId("hgQuality");
    var q=sel?sel.value:"1080p";
    var badge=byId("hgxQualityBadge");
    if(badge)badge.textContent=LABEL[q]||"1080P";
    var box=byId("hgxSeg");
    if(!box)return;
    var list=box.querySelectorAll("button[data-q]");
    for(var i=0;i<list.length;i++){
      var b=list[i];
      if(b.getAttribute("data-q")===q)b.classList.add("on");else b.classList.remove("on");
    }
  }
  var HG_SRCS=[["short_play","短剧"],["comic_series","漫剧"],["ai_series","AI短剧"],
               ["recommend","推荐榜"],["hot","热播榜"],["new","新剧榜"]];
  var HG_EN=["short_play","comic_series","ai_series","recommend","hot","new"];   // 默认全开；由 /v/api/ext/hongguo/sources 同步
  function hgSrcOn(src){
    for(var i=0;i<HG_EN.length;i++){if(HG_EN[i]===src)return true;}
    return false;
  }
  function buildChips(){
    var box=byId("hgSources");
    if(!box)return;
    box.innerHTML=HG_SRCS.map(function(s){
      var on=hgSrcOn(s[0]);
      return '<button type="button" class="hgx-chip'+(on?" on":"")+'" data-hgsrc="'+s[0]+'"'
        +' title="'+(on?"点击后「红果短剧」不再显示":"点击后「红果短剧」内显示")+s[1]+'内容">'+s[1]+'</button>';
    }).join("");
    box.dataset.ready="1";
    if(!box.dataset.bind){
      box.dataset.bind="1";
      box.addEventListener("click",function(ev){
        var b=ev.target.closest?ev.target.closest("[data-hgsrc]"):null;
        if(b)hgToggleSrc(b.getAttribute("data-hgsrc"),b);
      });
    }
  }
  async function hgLoadSrc(){
    try{
      var r=await fetch("/v/api/ext/hongguo/sources",{credentials:"same-origin"});
      var j=await r.json();
      if(j&&j.code===0&&j.data&&j.data.enabled){HG_EN=j.data.enabled.slice();}
    }catch(e){}
    buildChips();
  }
  async function hgToggleSrc(src,btn){
    if(!src||btn.dataset.busy==="1")return;
    var on=!hgSrcOn(src);
    btn.dataset.busy="1";
    try{
      var r=await jpost("/v/api/ext/hongguo/sources",{source:src,on:on});
      if(r&&r.code===0){
        if(r.data&&r.data.enabled)HG_EN=r.data.enabled.slice();
        else if(on)HG_EN.push(src); else HG_EN=HG_EN.filter(function(x){return x!==src;});
        btn.classList.toggle("on",on);
        toast(on?"「红果短剧」内已显示"+btn.textContent:"「红果短剧」内已隐藏"+btn.textContent);
      }else toast((r&&r.msg)||"设置失败","fail");
    }catch(e){toast("设置失败","fail");}
    btn.dataset.busy="";
  }
  function syncWarn(){ /* 链路提示条已移除，保留空实现以兼容旧的 syncAll 调用 */ }
  function syncLatency(){
    var src=byId("hgStLatency");
    var dst=byId("hgxLatency");
    if(!src||!dst)return;
    var m=/([0-9]+)\s*ms/.exec(src.textContent||"");
    dst.textContent=m?m[1]+" ms":"—";
  }
  /* 逐个试探调用：任何一个面板函数缺失/抛错都不能中断脚本后续执行
     （此前 syncTvQuality 已不存在，硬调用导致整个脚本中断，
       媒体库页的 const LP / lpLoad 永远没被定义，页面卡在“正在读取”） */
  function syncAll(){
    var fns=[syncQuality,syncWarn,syncLatency];
    for(var i=0;i<fns.length;i++){
      try{ if(typeof fns[i]==="function")fns[i](); }catch(e){}
    }
  }
  window.hgxSync=syncAll;
  var BS_DEFAULT=null, BS_HG="影视聚合·管理台";
  function syncBrand(){
    var el=document.querySelector(".brand-sub"); if(!el)return;
    if(BS_DEFAULT===null)BS_DEFAULT=el.textContent;
    var pg=document.getElementById("page-hongguo");
    var on=!!(pg&&pg.classList.contains("active"));
    var want=on?BS_HG:BS_DEFAULT;
    var pn=document.getElementById("currentPageName");
    if(pn&&on&&pn.textContent!=="红果短剧")pn.textContent="红果短剧";
    if(el.textContent!==want)el.textContent=want;
  }
  window.hgxSyncBrand=syncBrand;
  var _sp=window.switchPage;
  if(typeof _sp==="function"){
    window.switchPage=function(){ var r=_sp.apply(this,arguments); setTimeout(syncBrand,0); return r; };
  }
  if(document.readyState==="loading"){document.addEventListener("DOMContentLoaded",function(){setTimeout(syncBrand,30);});}
  else{setTimeout(syncBrand,30);}
  var _fill=window.hgFillLibrary;
  if(typeof _fill==="function"){
    window.hgFillLibrary=function(d){ var r=_fill.apply(this,arguments); syncAll(); return r; };
  }
  var _load=window.hgLoadStatus;
  if(typeof _load==="function"){
    window.hgLoadStatus=function(){ var r=_load.apply(this,arguments); syncAll(); return r; };
  }
  /* 全选 / 反选：前端即时切换选中态，再串行同步后端，避免并发请求互相覆盖与 DOM 反复重建 */
  async function hgApplyAll(mode){
    var box=document.getElementById("hgSources");
    if(!box)return {ok:false,total:0};
    var btns=Array.prototype.slice.call(box.querySelectorAll("[data-hgsrc]"));
    if(!btns.length)return {ok:false,total:0};
    var want=!!mode, n=0;
    for(var i=0;i<btns.length;i++){
      var btn=btns[i], src=btn.getAttribute("data-hgsrc");
      if(hgSrcOn(src)===want)continue;
      var onNow=want;
      btn.classList.toggle("on",onNow);
      if(typeof hgSrcCount==="function")hgSrcCount();
      try{
        var r=await jpost("/v/api/ext/hongguo/sources",{source:src,on:onNow});
        if(r&&r.code===0){
          if(r.data&&r.data.enabled)HG_EN=r.data.enabled.slice();
          else if(onNow){if(HG_EN.indexOf(src)<0)HG_EN.push(src);}
          else HG_EN=HG_EN.filter(function(x){return x!==src;});
          n++;
        }else{btn.classList.toggle("on",!onNow);}
      }catch(e){btn.classList.toggle("on",!onNow);}
    }
    btns.forEach(function(b){b.classList.toggle("on",hgSrcOn(b.getAttribute("data-hgsrc")));});
    if(typeof hgSrcCount==="function")hgSrcCount();
    return {ok:true,total:n,want:want};
  }
  // 本区块在 IIFE 内，把数据源渲染入口暴露给页面上其它脚本使用
  window.buildChips=buildChips;
  window.hgLoadSrc=hgLoadSrc;
  window.hgSrcApply=hgApplyAll;
  var _render=window.renderHongguo;
  if(typeof _render==="function"){
    window.renderHongguo=function(){ var r=_render.apply(this,arguments); hgLoadSrc(); syncAll(); return r; };
  }
  document.addEventListener("click",function(ev){
    var b=ev.target.closest?ev.target.closest("#hgxSeg button[data-q]"):null;
    if(!b)return;
    var sel=byId("hgQuality");
    if(sel){
      sel.value=b.getAttribute("data-q");
      syncQuality();
    }
  });
  hgLoadSrc(); syncAll();
  setTimeout(function(){ hgLoadSrc(); syncAll(); },0);
})();

/* ============================================================
   媒体库页 · 设计稿复刻脚本
   数据源：LIBS（/v/api/ext/libs，已有）+ /v/api/ext/lib/live（同步时间与状态）
   改动原则：只读现有全局数据并追加渲染，不替换既有 loadLibs/renderLibrary 行为
   ============================================================ */
/* 用 var 而非 const：早期切页回调可能在脚本尚未执行到这里时就调用 lpLoad，
   var 只是 undefined（可安全判空返回），const 会抛 TDZ 让整页数据拉不起来 */
var LP={rows:[],live:{},summary:{},tab:"all",q:"",sort:"name",page:1,size:10};

function lpEsc(x){
  const t=(x==null?"":String(x));
  if(typeof esc==="function")return esc(t);
  return t.replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
}
function lpNum(n){
  const v=Number(n);
  if(n==null||n===""||isNaN(v))return "—";
  return v.toLocaleString("en-US");
}
function lpPad(x){return String(x).padStart(2,"0");}
function lpSameDay(a,b){return a.getFullYear()===b.getFullYear()&&a.getMonth()===b.getMonth()&&a.getDate()===b.getDate();}
function lpTime(ts){
  if(!ts)return "";
  const d=new Date(ts*1000),n=new Date(),hm=lpPad(d.getHours())+":"+lpPad(d.getMinutes());
  if(lpSameDay(d,n))return "今天 "+hm;
  if(lpSameDay(d,new Date(n.getTime()-864e5)))return "昨天 "+hm;
  return (d.getMonth()+1)+"-"+lpPad(d.getDate())+" "+hm;
}
function lpAgo(ts){
  if(!ts)return "—";
  const sec=Math.max(0,Date.now()/1000-ts);
  if(sec<60)return "刚刚";
  if(sec<3600)return Math.floor(sec/60)+" 分钟前";
  if(sec<86400)return Math.floor(sec/3600)+" 小时前";
  return Math.floor(sec/86400)+" 天前";
}
function lpKeyCode(key){
  const k=String(key||"");
  const p=k.split(":");
  return p.length>1?p[1]:k;
}
function lpType(key){
  const k=String(key||"");
  if(k.indexOf("chart:")===0||k.indexOf("catalog:")===0||k.indexOf("custom:")===0||k.indexOf("standalone:")===0)return "资源站聚合";
  if(k==="hongguo")return "短剧聚合";
  if(k==="t4")return "选片聚合";
  if(k.indexOf("xlib:")===0)return "网盘 / WebDAV";
  if(k.indexOf("guard")===0)return "加固源聚合";
  return "虚拟库";
}
function lpStateOf(L,st){
  if(L.hidden)return "off";
  if(st&&st.state==="syncing")return "syncing";
  if(st&&st.state==="timeout")return "timeout";
  return "on";
}
/* T4 选片只在「在线库配置」里维护开关，不进库列表 */
function lpT4Key(L){
  const k=String((L&&L.key)||"");
  return k==="t4"||k.indexOf("t4:")===0||String((L&&L.kind)||"")==="t4";
}
function lpBuild(){
  const live=LP.live||{};
  LP.rows=(LIBS||[]).filter(function(L){return !lpT4Key(L);}).map(function(L){
    const st=live[L.key]||{};
    return {key:L.key,title:L.title||L.key,count:L.count||0,hidden:!!L.hidden,pinned:!!L.pinned,
            code:lpKeyCode(L.key),type:lpType(L.key),
            ok_ts:st.ok_ts||0,err_ts:st.err_ts||0,err:st.err||"",
            state:lpStateOf(L,st)};
  });
  LP.counts={
    all:LP.rows.length,
    on:LP.rows.filter(function(x){return x.state==="on"||x.state==="syncing";}).length,
    off:LP.rows.filter(function(x){return x.state==="off";}).length,
    err:LP.rows.filter(function(x){return x.state==="timeout";}).length
  };
  const setT=function(id,v){const el=$(id);if(el)el.textContent=v;};
  setT("lpCAll",LP.counts.all);setT("lpCOn",LP.counts.on);setT("lpCOff",LP.counts.off);setT("lpCErr",LP.counts.err);
  const items=LP.rows.reduce(function(a,x){return a+(Number(x.count)||0);},0);
  const last=(LP.summary&&LP.summary.last_sync)||LP.rows.reduce(function(a,x){return Math.max(a,x.ok_ts||0);},0);
  const sum=$("lpSummary");
  if(sum)sum.innerHTML="共 <b>"+lpNum(LP.counts.all)+"</b> 个媒体库 · <b>"+lpNum(items)+"</b> 个条目 · 最近同步 "+(last?lpAgo(last):"—");
  lpRender();
}
async function lpLoad(){
  if(!LP)return;            /* 脚本还没执行到 var LP 时被提前调用：直接跳过，后面 lpPoke 会自动补拉 */
  try{
    const r=await jget("/v/api/ext/lib/live");
    LP.live=(r&&r.data&&r.data.libs)||{};
    LP.summary=(r&&r.data&&r.data.summary)||{};
  }catch(e){LP.live={};LP.summary={};}
  if(!(LIBS&&LIBS.length)){try{await loadLibs();}catch(e){}}
  lpBuild();
}
function lpFiltered(){
  const q=(LP.q||"").trim().toLowerCase();
  let arr=(LP.rows||[]).filter(function(L){
    if(LP.tab==="on"&&!(L.state==="on"||L.state==="syncing"))return false;
    if(LP.tab==="off"&&L.state!=="off")return false;
    if(LP.tab==="err"&&L.state!=="timeout")return false;
    if(!q)return true;
    const hay=(String(L.title)+" "+String(L.code)+" "+String(L.type)).toLowerCase();
    return hay.indexOf(q)>=0;
  });
  if(LP.sort==="name")arr.sort(function(a,b){return String(a.title).localeCompare(String(b.title),"zh-Hans-CN");});
  else if(LP.sort==="time")arr.sort(function(a,b){return (b.ok_ts||0)-(a.ok_ts||0);});
  else arr.sort(function(a,b){return (Number(b.count)||0)-(Number(a.count)||0);});
  return arr;
}
function lpBadge(state){
  if(state==="syncing")return '<span class="lp-badge syncing"><i></i>同步中</span>';
  if(state==="timeout")return '<span class="lp-badge timeout"><i></i>超时</span>';
  if(state==="off")return '<span class="lp-badge off"><i></i>停用</span>';
  return '<span class="lp-badge on"><i></i>启用</span>';
}
var LV_VIEWS=["list","config","order","acl"];
function lvShow(view){
  var v=LV_VIEWS.indexOf(String(view||""))>=0?String(view):"list";
  LV_VIEWS.forEach(function(n){
    var el=$("lvView"+n.charAt(0).toUpperCase()+n.slice(1));
    if(el)el.hidden=(n!==v);
  });
  var seg=$("lvSeg");
  if(seg)Array.prototype.forEach.call(seg.querySelectorAll("button[data-view]"),function(b){
    b.classList.toggle("on",b.getAttribute("data-view")===v);
  });
  try{
    if(v==="order"){
      renderLibManage();
      if(typeof loadLocalLibs==="function")loadLocalLibs();
      var p=(typeof LIBMETA!=="undefined"&&LIBMETA.placement)||"front";
      if($("libPlacement"))$("libPlacement").value=p;
      if($("anchorWrap"))$("anchorWrap").style.display=p==="after"?"":"none";
    }else if(v==="acl"){
      renderAcl();
    }else if(v==="config"){
      lvStamp();
    }
  }catch(e){}
}
function lvStamp(){
  [["hotBadge","hotEnabled"],["catBadge","catEnabled"],["t4Badge","t4Enabled"]].forEach(function(p){
    var tag=$(p[0]),cb=$(p[1]);if(!tag)return;
    var on=!!(cb&&cb.checked);
    tag.className="lv-tag "+(on?"on":"off");
    tag.textContent=on?"已开启":"已关闭";
  });
}
function lpOpenNew(){
  var m=$("lpNewModal");
  if(m)m.hidden=false;
  try{if(typeof loadCustomLibs==="function")loadCustomLibs();}catch(e){}
}
function lpCloseNew(){
  var m=$("lpNewModal");
  if(m)m.hidden=true;
}
function lvT4Keys(){
  return orderedManageLibs().filter(function(L){return lpT4Key(L);}).map(function(L){return L.key;});
}
function lvOrderWithT4(keys){
  var all=orderedManageLibs().map(function(L){return L.key;});
  var t4=lvT4Keys(),list=[];
  (keys||[]).forEach(function(k){
    if(k&&all.indexOf(k)>=0&&t4.indexOf(k)<0&&list.indexOf(k)<0)list.push(k);
  });
  var prev=(LIBMETA.order||[]).filter(function(k){return all.indexOf(k)>=0;});
  var out=[],bi=0;
  for(var i=0;i<prev.length;i++){
    if(t4.indexOf(prev[i])>=0)out.push(prev[i]);
    else{
      if(bi<list.length)out.push(list[bi]);
      bi++;
    }
  }
  while(bi<list.length){out.push(list[bi]);bi++;}
  list.forEach(function(k){if(out.indexOf(k)<0)out.push(k);});
  return out;
}
async function lvSaveOrder(keys){
  var arr=orderedManageLibs().map(function(L){return L.key;});
  var t4=lvT4Keys();
  var base=(keys||[]).filter(function(k){return arr.indexOf(k)>=0&&t4.indexOf(k)<0;});
  var order=lvOrderWithT4(base);
  LIBMETA.order=order;
  var body={order:order,placement:LIBMETA.placement};
  if(LIBMETA.placement==="after"&&LIBMETA.anchor)body.anchor=LIBMETA.anchor;
  try{
    var r=await jpost("/v/api/ext/lib/order",body);
    if(r&&r.code===0){
      await loadLibs();
      renderLibManage();
      try{renderLibrary();}catch(e){}
      toast("顺序已保存");
    }else{
      renderLibManage();
      toast((r&&r.msg)||"排序保存失败","fail");
    }
  }catch(e){
    renderLibManage();
    toast("排序保存失败","fail");
  }
}
function lvReorder(fromKey,toKey){
  var box=$("libManage");if(!box)return;
  var rows=Array.prototype.slice.call(box.querySelectorAll(".lv-row"));
  var keys=rows.map(function(r){return r.getAttribute("data-key");});
  var from=keys.indexOf(fromKey),to=keys.indexOf(toKey);
  if(from<0||to<0||from===to)return;
  var el=rows[from],ref=rows[to];
  if(from<to)box.insertBefore(el,ref.nextSibling);
  else box.insertBefore(el,ref);
  var next=Array.prototype.map.call(box.querySelectorAll(".lv-row"),function(r){return r.getAttribute("data-key");});
  lvSaveOrder(next);
}
function lvBindDrag(box){
  if(!box||box.getAttribute("data-drag")==="1")return;
  box.setAttribute("data-drag","1");
  var cur=null;
  box.addEventListener("dragstart",function(e){
    var h=e.target.closest?e.target.closest(".lv-grip"):null;
    if(!h)return;
    cur=h.closest(".lv-row");
    if(!cur)return;
    cur.classList.add("dragging");
    try{e.dataTransfer.setData("text/plain",cur.getAttribute("data-key"));
        e.dataTransfer.effectAllowed="move";}catch(err){}
  });
  box.addEventListener("dragover",function(e){
    if(!cur)return;
    var row=e.target.closest?e.target.closest(".lv-row"):null;
    if(!row||row===cur)return;
    e.preventDefault();
    Array.prototype.forEach.call(box.querySelectorAll(".lv-row.over"),function(r){r.classList.remove("over");});
    row.classList.add("over");
  });
  box.addEventListener("drop",function(e){
    if(!cur)return;
    var row=e.target.closest?e.target.closest(".lv-row"):null;
    if(!row||row===cur)return;
    e.preventDefault();
    row.classList.remove("over");
    var from=cur.getAttribute("data-key"),to=row.getAttribute("data-key");
    cur.classList.remove("dragging");cur=null;
    lvReorder(from,to);
  });
  box.addEventListener("dragend",function(){
    if(cur)cur.classList.remove("dragging");
    cur=null;
    Array.prototype.forEach.call(box.querySelectorAll(".lv-row.over"),function(r){r.classList.remove("over");});
  });
}
function lpRender(){
  const body=$("lpBody");if(!body)return;
  const arr=lpFiltered();
  const pages=Math.max(1,Math.ceil(arr.length/LP.size));
  if(LP.page>pages)LP.page=pages;
  const from=(LP.page-1)*LP.size,rows=arr.slice(from,from+LP.size);
  if(!rows.length){
    body.innerHTML='<tr><td colspan="5" class="lp-empty">没有符合条件的媒体库</td></tr>';
  }else{
    body.innerHTML=rows.map(function(L){
      const last=L.ok_ts?lpTime(L.ok_ts):'<span class="lp-dash">—</span>';
      return '<tr data-key="'+lpEsc(L.key)+'">'
        +'<td><div class="lp-name"><b title="'+lpEsc(L.title)+'">'+lpEsc(L.title)+'</b><span>'+lpEsc(L.code)+'</span></div></td>'
        +'<td>'+lpEsc(L.type)+'</td>'
        +'<td class="lp-num" title="'+(L.count>0?"已索引条目":"尚未建立索引，点上方「同步全部」即可建库")+'">'+(L.count>0?lpNum(L.count):'—')+'</td>'
        +'<td>'+last+'</td>'
        +'<td><div class="lp-state">'+lpBadge(L.state)
        +'<button class="lv-sw '+(L.hidden?'':'on')+'" data-act="toggle" data-key="'+lpEsc(L.key)+'" title="'+(L.hidden?'已停用，点击启用':'已启用，点击停用')+'"></button>'
        +'</div></td></tr>';
    }).join("");
  }
  const range=$("lpRange");
  if(range)range.textContent=(arr.length?("显示 "+(from+1)+"-"+(from+rows.length)+" 项，共 "+arr.length+" 项"):"共 0 项");
  const pager=$("lpPages");
  if(pager){
    let h='<button '+(LP.page<=1?"disabled":"")+' data-go="'+(LP.page-1)+'">‹</button>';
    for(let i=1;i<=pages;i++)h+='<button class="'+(i===LP.page?"is-on":"")+'" data-go="'+i+'">'+i+'</button>';
    h+='<button '+(LP.page>=pages?"disabled":"")+' data-go="'+(LP.page+1)+'">›</button>';
    pager.innerHTML=h;
  }
}
function lpGo(n){
  const arr=lpFiltered(),pages=Math.max(1,Math.ceil(arr.length/LP.size));
  LP.page=Math.min(Math.max(1,n),pages);lpRender();
}
async function lpToggle(key){
  const L=(LP.rows||[]).find(function(x){return x.key===key;});
  if(!L)return;
  const hidden=!L.hidden;
  try{
    const r=await jpost("/v/api/ext/lib/visibility",{key:key,hidden:hidden});
    if(r&&r.code===0){
      if(typeof toast==="function")toast(hidden?"已停用（影视端不再显示）":"已启用");
      await loadLibs();
      if(typeof renderLibManage==="function")renderLibManage();
      await lpLoad();
    }else if(typeof toast==="function")toast((r&&r.msg)||"设置失败","fail");
  }catch(e){if(typeof toast==="function")toast("设置失败","fail");}
}
async function lpSync(key,btn){
  const old=btn?btn.textContent:"";
  if(btn){btn.disabled=true;btn.textContent="同步中…";}
  try{
    const r=await jpost("/v/api/ext/lib/sync",{key:key});
    if(typeof toast==="function")toast((r&&r.code===0)?("同步完成 · "+(r.msg||"已更新")):((r&&r.msg)||"同步失败"),(r&&r.code===0)?undefined:"fail");
  }catch(e){if(typeof toast==="function")toast("同步失败","fail");}
  if(btn){btn.disabled=false;btn.textContent=old;}
  /* 同步会真正建库/预取，条目数需要重拉 libs 才能刷新，不能只刷 live */
  try{await loadLibs();}catch(e){}
  try{if(typeof renderLibManage==="function")renderLibManage();}catch(e){}
  try{if(typeof loadCustomLibs==="function")await loadCustomLibs();}catch(e){}
  await lpLoad();
}
/* 同步全部：仅对后端 /v/api/ext/lib/sync 支持的 key 类型逐个触发，串行执行并显示进度 */
async function lpSyncAll(){
  const btn=$("lpSyncAllBtn");
  if(!btn||btn.disabled)return;
  if(!(LP.rows&&LP.rows.length)){try{await lpLoad();}catch(e){}}
  const re=/^(chart|catalog|custom|hongguo)(:|$)/;
  const list=(LP.rows||[]).filter(function(L){return re.test(String(L.key||""));});
  if(!list.length){if(typeof toast==="function")toast("没有可同步的媒体库","fail");return;}
  const total=list.length,label=btn.textContent;
  let ok=0,bad=0;
  btn.disabled=true;
  btn.setAttribute("aria-busy","true");
  for(let i=0;i<total;i++){
    btn.textContent="同步中 "+(i+1)+"/"+total;
    try{
      const r=await jpost("/v/api/ext/lib/sync",{key:list[i].key});
      if(r&&r.code===0)ok++;else bad++;
    }catch(e){bad++;}
  }
  btn.disabled=false;
  btn.removeAttribute("aria-busy");
  btn.textContent=label||"同步全部";
  /* 同步会真正建库/预取，条目数需要重拉 libs 才能刷新，不能只刷 live */
  try{await loadLibs();}catch(e){}
  try{if(typeof renderLibManage==="function")renderLibManage();}catch(e){}
  try{if(typeof loadCustomLibs==="function")await loadCustomLibs();}catch(e){}
  try{await lpLoad();}catch(e){}
  if(typeof toast==="function"){
    toast(bad?("同步完成：成功 "+ok+" 个，失败 "+bad+" 个"):("同步完成：成功 "+ok+" 个媒体库"),bad?"fail":undefined);
  }
}
function lpEdit(key){
  const k=String(key||"");
  let el=null;
  if(k.indexOf("chart:")===0){lvShow("config");el=$("hotLibs");}
  else if(k.indexOf("catalog:")===0){lvShow("config");el=$("catLibs");}
  else if(k==="t4"){lvShow("config");el=$("t4Libs");}
  else if(k.indexOf("custom:")===0){lpOpenNew();el=$("customLibs");}
  else {lvShow("order");el=$("libManage");}
  if(!el)return;
  el.scrollIntoView({behavior:"smooth",block:"center"});
  const prev=el.style.boxShadow;
  el.style.transition="box-shadow .25s";
  el.style.boxShadow="0 0 0 3px var(--ring)";
  setTimeout(function(){el.style.boxShadow=prev;},1200);
}
(function lpBind(){
  const vseg=$("lvSeg");
  if(vseg)vseg.addEventListener("click",function(e){
    const b=e.target.closest("button[data-view]");if(!b)return;
    lvShow(b.getAttribute("data-view"));
  });
  document.addEventListener("keydown",function(e){
    if(e.key==="Escape"||e.keyCode===27){const m=$("lpNewModal");if(m&&!m.hidden)lpCloseNew();}
  });
  const tabs=$("lpTabs");
  if(tabs)tabs.addEventListener("click",function(e){
    const b=e.target.closest(".lp-tab");if(!b)return;
    Array.prototype.forEach.call(tabs.querySelectorAll(".lp-tab"),function(x){x.classList.toggle("is-on",x===b);});
    LP.tab=b.getAttribute("data-f")||"all";LP.page=1;lpRender();
  });
  const body=$("lpBody");
  if(body)body.addEventListener("click",function(e){
    const b=e.target.closest("[data-act]");if(!b)return;
    const act=b.getAttribute("data-act"),key=b.getAttribute("data-key");
    if(act==="toggle"){if(b.classList)b.classList.toggle("on");lpToggle(key);}
    else if(act==="sync")lpSync(key,b);
    else if(act==="edit")lpEdit(key);
  });
  const pager=$("lpPages");
  if(pager)pager.addEventListener("click",function(e){
    const b=e.target.closest("button[data-go]");if(!b||b.disabled)return;
    lpGo(Number(b.getAttribute("data-go")));
  });
  /* 既有渲染函数执行后同步新版表格：数据变了表格就要跟着变 */
  if(typeof window.renderLibrary==="function"){
    const _rl=window.renderLibrary;
    window.renderLibrary=function(){try{_rl.apply(window,arguments);}catch(e){}try{lpBuild();}catch(e){}try{lvStamp();}catch(e){}};
  }
  /* 进入媒体库页即加载新版表格：同时兼容切页函数、导航点击与 class 变化 */
  var _lpPage=document.getElementById("page-library");
  var _lpOn=false, _lpTry=0;
  function lpPoke(){
    var el=document.getElementById("page-library");
    if(!el)return;
    var on=el.classList.contains("active");
    /* 停留媒体库页且还没有数据时补拉一次，最多 3 秒一次，避免接口异常时每 600ms 打一次 */
    if(on&&!(LP&&LP.rows&&LP.rows.length)&&Date.now()-_lpTry>3000){
      _lpTry=Date.now();
      try{lpLoad();}catch(e){}
    }
    _lpOn=on;
  }
  if(_lpPage){
    try{new MutationObserver(lpPoke).observe(_lpPage,{attributes:true,attributeFilter:["class"]});}catch(e){}
  }
  document.addEventListener("click",function(e){
    var t=e.target&&e.target.closest?e.target.closest('[data-page="library"]'):null;
    if(t)setTimeout(lpPoke,40);
  },true);
  setInterval(lpPoke,600);
  lpPoke();
  window.lpPoke=lpPoke;
})();

</script>
</body>
</html>
"""
