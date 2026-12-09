#!/usr/bin/env bash
# movie-ext Node.js 运行时保障
#
# 插件不再内置 Node 运行时。安装/升级时的运行时保障顺序：
#   1) 应用中心 nodejs 应用（默认 nodejs_v24）：未安装则调用 appcenter-cli 自动安装并等待就绪；
#   2) 插件私有副本 <APPDATA>/node（历史遗留，仅在应用中心不可用时兜底）；
#   3) 系统 PATH 中的 node；
#   4) 以上全无：按锁定版本下载官方 linux-x64 运行时到插件数据目录。
#
# 用法：
#   bash deploy/ensure_node.sh --check          # 仅检测，打印可用 node 路径（无则退出 1）
#   bash deploy/ensure_node.sh --install        # 检测，缺失时自动下载安装
#   bash deploy/ensure_node.sh --print-bin      # 打印可用 node 绝对路径（无则空）
#   bash deploy/ensure_node.sh --json           # 输出 JSON（供管理台/脚本消费）
#
# 环境变量：
#   FNMEDIA_NODE_VERSION    锁定下载版本（默认见下方 DEFAULT_NODE_VERSION）
#   FNMEDIA_NODE_MIN_MAJOR  可接受的最低大版本（默认 18）
#   FNMEDIA_NODE_BIN        显式指定 node 可执行文件（优先级最高）
#   FNMEDIA_APPDATA         插件数据目录（默认按 TRIM_PKGVAR / /volX/@appdata/movie-ext 推断）
#   FNMEDIA_NODE_MIRRORS    自定义镜像前缀（空格分隔，会拼上 /<VER>/node-<VER>-linux-x64.tar.xz）
#   FNMEDIA_APPCENTER_NODE_APP     期望由应用中心提供的 Node 应用名（默认 nodejs_v24）
#   FNMEDIA_APPCENTER_NODE_ENABLE  是否允许 --install 时自动安装应用中心 Node（默认 1）
#   FNMEDIA_APPCENTER_NODE_WAIT    等待应用中心装完的最长秒数（默认 240）
set -uo pipefail

MIN_MAJOR="${FNMEDIA_NODE_MIN_MAJOR:-18}"
DEFAULT_NODE_VERSION="${FNMEDIA_NODE_VERSION:-v24.23.0}"
APPCENTER_NODE_APP="${FNMEDIA_APPCENTER_NODE_APP:-nodejs_v24}"
APPCENTER_NODE_ENABLE="${FNMEDIA_APPCENTER_NODE_ENABLE:-1}"
APPCENTER_NODE_WAIT="${FNMEDIA_APPCENTER_NODE_WAIT:-240}"
ACTION="--check"

for arg in "$@"; do
  case "$arg" in
    --check|--install|--print-bin|--json) ACTION="$arg" ;;
    -h|--help) sed -n '2,30p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "[node] 未知参数：$arg" >&2; exit 2 ;;
  esac
done

log() { echo "[node] $*"; }

# ------------------------------------------------------------------ 位置

appdata_dir() {
  if [ -n "${FNMEDIA_APPDATA:-}" ]; then
    echo "${FNMEDIA_APPDATA}"; return
  fi
  if [ -n "${TRIM_PKGVAR:-}" ] && [ -d "${TRIM_PKGVAR}" ]; then
    echo "${TRIM_PKGVAR}"; return
  fi
  local d
  for d in /vol*/@appdata/movie-ext; do
    [ -d "$d" ] && { echo "$d"; return; }
  done
  echo "/vol1/@appdata/movie-ext"
}

APPDATA="$(appdata_dir)"
PRIVATE_NODE="${APPDATA}/node"
PRIVATE_BIN="${PRIVATE_NODE}/bin/node"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# 随包携带的兼容库（只有几十 KB）：官方 linux-x64 运行时是 libatomic 动态依赖，
# 而飞牛这类精简 Debian 默认不带 libatomic.so.1，缺了会直接 exec 失败。
COMPAT_DIR="${FNMEDIA_NODE_COMPAT:-${SCRIPT_DIR}/node-compat}"

# ------------------------------------------------------------------ 检测

# 校验候选 node 可用且大版本达标；成功时打印规范化版本号并返回 0
node_version_ok() {
  local bin="$1"
  [ -n "$bin" ] || return 1
  [ -x "$bin" ] || return 1
  local ver
  ver="$("$bin" -v 2>/dev/null)" || return 1
  case "$ver" in
    v[0-9]*) ;;
    *) return 1 ;;
  esac
  local major="${ver#v}"
  major="${major%%.*}"
  case "$major" in
    ''|*[!0-9]*) return 1 ;;
  esac
  [ "$major" -ge "$MIN_MAJOR" ] || return 1
  echo "$ver"
}

# 列出应用中心 nodejs 应用提供的 node 候选：
# 先是指定应用（默认 nodejs_v24），再是其它 nodejs_v* 应用（按版本号降序）。
# 飞牛可能把应用装在 /usr/local/apps/@appcenter 或 /volX/@appcenter，内部层级也不完全统一，
# 这里把 bin/node、repo/bin/node、<子目录>/bin/node 三种布局都覆盖。
appcenter_node_bins() {
  local root c via_app
  local -a dirs=()
  for root in /usr/local/apps/@appcenter /vol*/@appcenter; do
    [ -d "$root" ] || continue
    for c in "${root}/${APPCENTER_NODE_APP}/bin/node" \
             "${root}/${APPCENTER_NODE_APP}/repo/bin/node" \
             "${root}/${APPCENTER_NODE_APP}"/*/bin/node; do
      [ -e "$c" ] && echo "$c"
    done
  done
  for via_app in /usr/local/apps/@appcenter/nodejs_v* /vol*/@appcenter/nodejs_v*; do
    [ -d "$via_app" ] || continue
    [ "$(basename "$via_app")" = "$APPCENTER_NODE_APP" ] && continue
    dirs+=("$via_app")
  done
  if [ "${#dirs[@]}" -gt 0 ]; then
    while IFS= read -r via_app; do
      [ -n "$via_app" ] || continue
      for c in "${via_app}/bin/node" "${via_app}/repo/bin/node" "${via_app}"/*/bin/node; do
        [ -e "$c" ] && echo "$c"
      done
    done < <(printf '%s\n' "${dirs[@]}" | sort -Vr)
  fi
}

# 应用中心 node 是否已经可用；可用时打印其 bin 路径
appcenter_node_bin() {
  local c ver
  while IFS= read -r c; do
    [ -n "$c" ] || continue
    if ver="$(node_version_ok "$c")"; then
      echo "$c"; return 0
    fi
  done <<EOF
$(appcenter_node_bins)
EOF
  return 1
}

# 按优先级列出候选：显式配置 > 应用中心 nodejs（默认 nodejs_v24）> 插件私有 > 系统 PATH
probe() {
  local c ver
  if [ -n "${FNMEDIA_NODE_BIN:-}" ] && ver="$(node_version_ok "${FNMEDIA_NODE_BIN}")"; then
    echo "${FNMEDIA_NODE_BIN}|${ver}|explicit"; return 0
  fi
  while IFS= read -r c; do
    [ -n "$c" ] || continue
    if ver="$(node_version_ok "$c")"; then
      echo "${c}|${ver}|appcenter-nodejs"; return 0
    fi
  done <<EOF
$(appcenter_node_bins)
EOF
  if ver="$(node_version_ok "${PRIVATE_BIN}")"; then
    echo "${PRIVATE_BIN}|${ver}|plugin-private"; return 0
  fi
  if c="$(command -v node 2>/dev/null)" && ver="$(node_version_ok "$c")"; then
    echo "$c|${ver}|system-path"; return 0
  fi
  return 1
}

# ------------------------------------------------------------------ 应用中心拉起

# appcenter-cli 路径（应用中心不保证在普通用户 PATH 里）
appcenter_cli_bin() {
  local c
  for c in "$(command -v appcenter-cli 2>/dev/null)" \
           /usr/local/bin/appcenter-cli \
           /usr/trim/bin/appcenter-cli; do
    [ -n "$c" ] && [ -x "$c" ] && { echo "$c"; return 0; }
  done
  return 1
}

# 以 root 身份执行 appcenter-cli：生命周期脚本本身就是 root，普通用户下退回 sudo -n
appcenter_cli() {
  local cli
  cli="$(appcenter_cli_bin)" || return 127
  if [ "$(id -u)" = "0" ]; then
    "$cli" "$@"
  elif sudo -n "$cli" "$@" 2>/dev/null; then
    return 0
  else
    "$cli" "$@"
  fi
}

# 从应用中心安装并等待 nodejs 就绪：这是“安装时自动拉起 nodejs_v24”的正路。
install_appcenter_node() {
  [ "${APPCENTER_NODE_ENABLE}" = "1" ] || { log "已按 FNMEDIA_APPCENTER_NODE_ENABLE=0 跳过应用中心 Node 拉起"; return 1; }
  local app="${APPCENTER_NODE_APP}" bin waited=0 cli
  if bin="$(appcenter_node_bin)"; then
    log "应用中心 Node 已就绪：${bin}"
    return 0
  fi
  if ! cli="$(appcenter_cli_bin)"; then
    log "未找到 appcenter-cli，跳过应用中心 ${app} 拉起"
    return 1
  fi
  log "应用中心未就绪 ${app}，执行 ${cli} install ${app}"
  appcenter_cli install "$app" 2>&1 | tail -n 20
  while [ "$waited" -lt "${APPCENTER_NODE_WAIT}" ]; do
    if bin="$(appcenter_node_bin)"; then
      log "应用中心 ${app} 安装完成：${bin} ($(node_version_ok "${bin}"))"
      return 0
    fi
    sleep 5
    waited=$((waited + 5))
  done
  log "等待应用中心 ${app} 就绪超时（${APPCENTER_NODE_WAIT}s），改用其它运行时"
  return 1
}

# ------------------------------------------------------------------ 安装

curl_get() {
  local url="$1" out="$2"
  command -v curl >/dev/null 2>&1 || return 1
  curl -fL --connect-timeout 10 --max-time 900 --retry 2 --retry-delay 2 \
       -sS -o "$out" "$url" 2>/dev/null && [ -s "$out" ]
}

# 运行时可直接执行（bin/node 可能是官方 ELF，也可能是我们生成的包装脚本）
runtime_runs() {
  [ -x "$1/bin/node" ] && "$1/bin/node" -v >/dev/null 2>&1
}

# 直接跑不起来时补兼容库：把随包 .so 拷进 <root>/lib，并把 bin/node 换成设置
# LD_LIBRARY_PATH 的包装脚本（真实二进制保留为 bin/node.bin）。
install_compat_wrapper() {
  local root="$1" so copied=0
  [ -d "${COMPAT_DIR}" ] || return 1
  mkdir -p "${root}/lib" 2>/dev/null || true
  for so in "${COMPAT_DIR}"/*.so*; do
    [ -e "$so" ] || continue
    if cp -f "$so" "${root}/lib/" 2>/dev/null; then copied=1; fi
  done
  [ "$copied" = "1" ] || return 1
  if [ ! -f "${root}/bin/node.bin" ]; then
    mv -f "${root}/bin/node" "${root}/bin/node.bin" || return 1
  fi
  cat > "${root}/bin/node" <<'NODE_WRAPPER'
#!/bin/sh
# 由 movie-ext 安装脚本生成：官方 Node 依赖 libatomic.so.1，精简系统常常缺失，
# 这里把随包携带的兼容库前置到 LD_LIBRARY_PATH，再 exec 真实二进制。
self_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd) || exit 1
root=$(dirname "$self_dir")
if [ -d "$root/lib" ]; then
  LD_LIBRARY_PATH="$root/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
  export LD_LIBRARY_PATH
fi
exec "$root/bin/node.bin" "$@"
NODE_WRAPPER
  chmod 0755 "${root}/bin/node" || return 1
  runtime_runs "$root"
}

# 官方包一半体积是编译头文件、npm 自带的 node_modules 和文档，红果内核只用
# node 本身（零第三方依赖），装完就裁掉。需要 npm 的环境置 FNMEDIA_NODE_KEEP_NPM=1。
trim_runtime() {
  local root="$1"
  if [ "${FNMEDIA_NODE_KEEP_NPM:-0}" != "1" ]; then
    rm -rf "${root}/lib/node_modules" 2>/dev/null || true
    rm -f "${root}/bin/npm" "${root}/bin/npx" 2>/dev/null || true
  fi
  rm -rf "${root}/include" "${root}/share" 2>/dev/null || true
  rm -f "${root}/CHANGELOG.md" "${root}/README.md" 2>/dev/null || true
}

download_and_install() {
  local ver="${FNMEDIA_NODE_VERSION:-$DEFAULT_NODE_VERSION}"
  local pkg="node-${ver}-linux-x64.tar.xz"
  local mirrors="${FNMEDIA_NODE_MIRRORS:-https://mirrors.tuna.tsinghua.edu.cn/nodejs-release https://cdn.npmmirror.com/binaries/node https://nodejs.org/dist}"
  local tmp_dir tarball m url ok=0

  command -v tar >/dev/null 2>&1 || { log "缺少 tar，无法解压 Node"; return 1; }
  if ! command -v xz >/dev/null 2>&1 && ! tar --help 2>/dev/null | grep -q -- '-J'; then
    log "缺少 xz，无法解压 .tar.xz"
    return 1
  fi

  mkdir -p "$APPDATA" 2>/dev/null || true
  tmp_dir="$(mktemp -d "${APPDATA}/.node-stage.XXXXXX" 2>/dev/null)" || {
    log "无法在 ${APPDATA} 创建临时目录"; return 1; }
  tarball="${tmp_dir}/${pkg}"

  log "本机未检测到可用 Node（>=${MIN_MAJOR}），开始自动安装 ${ver}（linux-x64）"
  for m in $mirrors; do
    url="${m%/}/${ver}/${pkg}"
    log "尝试下载：${url}"
    if curl_get "$url" "$tarball"; then ok=1; break; fi
    log "下载失败，切换下一个源"
  done
  if [ "$ok" != "1" ]; then
    rm -rf "$tmp_dir"
    log "所有镜像下载失败；请检查外网连通性，或手动安装 Node 后重试"
    return 1
  fi

  # 校验 sha256（能取到清单就校验，取不到不阻断）
  local sums
  if curl_get "$(dirname "$url")/SHASUMS256.txt" "${tmp_dir}/SHASUMS256.txt"; then
    sums="$(grep " ${pkg}\$" "${tmp_dir}/SHASUMS256.txt" 2>/dev/null | awk '{print $1}')"
    if [ -n "$sums" ]; then
      if command -v sha256sum >/dev/null 2>&1; then
        local got
        got="$(sha256sum "$tarball" | awk '{print $1}')"
        if [ "$got" != "$sums" ]; then
          rm -rf "$tmp_dir"
          log "sha256 校验失败（期望 ${sums}，实际 ${got}）"
          return 1
        fi
        log "sha256 校验通过"
      fi
    fi
  fi

  if ! tar -xJf "$tarball" -C "$tmp_dir" 2>/dev/null; then
    rm -rf "$tmp_dir"
    log "解压失败"
    return 1
  fi
  local extracted="${tmp_dir}/node-${ver}-linux-x64"
  if [ ! -x "${extracted}/bin/node" ]; then
    rm -rf "$tmp_dir"
    log "解压目录结构异常：未找到 bin/node"
    return 1
  fi
  if ! runtime_runs "$extracted"; then
    log "官方运行时直接运行失败（精简系统通常缺 libatomic.so.1），尝试补齐随包兼容库"
    if ! install_compat_wrapper "$extracted"; then
      rm -rf "$tmp_dir"
      log "解压后的 node 无法运行，兼容库补齐也失败（可能缺少其他系统库）"
      return 1
    fi
    log "已启用兼容库与启动包装：${extracted}/bin/node"
  fi

  trim_runtime "$extracted"
  if ! runtime_runs "$extracted"; then
    rm -rf "$tmp_dir"
    log "裁剪后 node 无法运行，已中止安装"
    return 1
  fi

  printf 'version=%s\nsource=%s\ninstalled_at=%s\n' \
    "$ver" "${url}" "$(date '+%Y-%m-%d %H:%M:%S')" > "${extracted}/.fnmedia-node"

  rm -rf "${PRIVATE_NODE}" 2>/dev/null || true
  if ! mv "$extracted" "${PRIVATE_NODE}"; then
    rm -rf "$tmp_dir"
    log "安装到 ${PRIVATE_NODE} 失败"
    return 1
  fi
  rm -rf "$tmp_dir"
  log "安装完成：${PRIVATE_BIN} ($("${PRIVATE_BIN}" -v 2>/dev/null))"
  return 0
}

# ------------------------------------------------------------------ 主流程

RESULT="$(probe || true)"

if [ "$ACTION" = "--install" ]; then
  # 安装/升级时优先把运行时对齐到应用中心 nodejs（默认 nodejs_v24）：
  # 即使插件私有副本还在，也先尝试拉起应用中心版本，成功后 probe 会优先选中它。
  if ! appcenter_node_bin >/dev/null 2>&1; then
    install_appcenter_node || true
  fi
  RESULT="$(probe || true)"
  if [ -z "$RESULT" ]; then
    download_and_install || exit 1
    RESULT="$(probe || true)"
  fi
fi

if [ -z "$RESULT" ]; then
  case "$ACTION" in
    --json)
      printf '{"ok":false,"reason":"no-node","min_major":%s,"private_dir":"%s"}\n' \
        "$MIN_MAJOR" "$PRIVATE_NODE"
      ;;
    --print-bin) : ;;
    *) log "未找到可用 Node（>=${MIN_MAJOR}）；可执行 $0 --install 自动安装" ;;
  esac
  exit 1
fi

BIN="${RESULT%%|*}"
REST="${RESULT#*|}"
VER="${REST%%|*}"
SRC="${REST##*|}"

case "$ACTION" in
  --print-bin) echo "$BIN" ;;
  --json)
    printf '{"ok":true,"bin":"%s","version":"%s","source":"%s","min_major":%s,"private_dir":"%s"}\n' \
      "$BIN" "$VER" "$SRC" "$MIN_MAJOR" "$PRIVATE_NODE"
    ;;
  *)
    log "已就绪：${BIN} (${VER}, 来源=${SRC})"
    ;;
esac
exit 0
