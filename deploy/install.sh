#!/usr/bin/env bash
# movie-ext（影视扩展）安装：渲染 systemd 单元（路径自适应）并启用可逆接管。
# 用法：sudo bash deploy/install.sh
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="$ROOT/.venv/bin/python"
SRC_IN="$ROOT/deploy/movie-ext.service.in"
DST="/etc/systemd/system/movie-ext.service"

if [ ! -x "$PY" ]; then
  echo "ERROR: 未找到虚拟环境 $PY；请先：python3 -m venv .venv && .venv/bin/pip install -r requirements.txt" >&2
  exit 1
fi

# 停掉可能存在的旧 transient/持久同名单元（supervise 会自动还原官方 socket）
systemctl stop movie-ext 2>/dev/null || true

# 渲染绝对路径
sed -e "s#@ROOT@#$ROOT#g" "$SRC_IN" > "$DST"
chmod 0644 "$DST"
systemctl daemon-reload
systemctl enable movie-ext.service
systemctl restart movie-ext.service

# 等待接管就绪：轮询取代固定 sleep，安装结果提示不再硬等 6s。
# 判据：服务 active 且接管 socket 已出现 → 立即返回（冷启动通常 0.2~1s）；
# 最坏情况（慢盘/官方影视未起）最多 20s，避免无限挂住应用中心的安装流程。
READY=0
for _i in $(seq 1 100); do
  if systemctl is-active --quiet movie-ext; then
    READY=1
    for _s in "${TRIM_APPDEST:-}/movie-ext.sock" "$ROOT/movie-ext.sock" "$ROOT/target/movie-ext.sock"; do
      if [ -n "$_s" ] && [ -S "$_s" ]; then READY=2; break; fi
    done
    if [ "$READY" = "2" ]; then break; fi
  fi
  sleep 0.2
done

if [ "$READY" -ge 1 ]; then
  echo "[OK] movie-ext（影视扩展）已安装并接管运行（ROOT=$ROOT）"
  echo "[OK] 管理页：https://<飞牛地址>/v/online-admin"
  echo "[OK] 卸载/还原：bash $ROOT/deploy/uninstall.sh"
else
  echo "ERROR: 服务未正常启动；journalctl -u movie-ext -n 50" >&2
  exit 1
fi
