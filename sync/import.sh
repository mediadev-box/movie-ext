#!/usr/bin/env bash
# 云端导入新源码（在云主机上执行）。
# 用法: ./sync/import.sh <tar.gz URL> [期望的 sha256]
# 说明: 只覆盖源码，自动复用旧目录里的 wheelhouse（避免每次重传 19MB）。
set -euo pipefail

URL="${1:?用法: ./sync/import.sh <tar.gz URL> [sha256]}"
WANT="${2:-}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

echo "[sync] 下载: $URL"
curl -sSL "$URL" -o "$TMP/src.tar.gz"
GOT="$(sha256sum "$TMP/src.tar.gz" | awk '{print $1}')"
echo "[sync] sha256: $GOT"
if [ -n "$WANT" ] && [ "$GOT" != "$WANT" ]; then
  echo "[sync] 校验失败，期望 $WANT，已中止（目录未改动）"
  exit 1
fi

mkdir -p "$TMP/new"
tar -xzf "$TMP/src.tar.gz" -C "$TMP/new"
SRC="$TMP/new/movie-ext"
[ -d "$SRC" ] || { echo "[sync] 压缩包结构异常，缺少 movie-ext/ 顶层目录"; exit 1; }

if [ ! -d "$SRC/wheelhouse" ] && [ -d "$ROOT/wheelhouse" ]; then
  cp -a "$ROOT/wheelhouse" "$SRC/wheelhouse"
  echo "[sync] 已复用旧 wheelhouse（$(ls "$SRC/wheelhouse"/*.whl 2>/dev/null | wc -l | tr -d ' ') 个 wheel）"
fi

NEW_VER="$(cat "$SRC/VERSION" 2>/dev/null || echo '?')"
OLD_VER="$(cat "$ROOT/VERSION" 2>/dev/null || echo '?')"
echo "[sync] 版本: $OLD_VER -> $NEW_VER"

rm -rf "$ROOT.old"
mv "$ROOT" "$ROOT.old"
mv "$SRC" "$ROOT"

echo "[sync] 完成，当前 VERSION=$(cat "$ROOT/VERSION")"
echo "[sync] 出包: cd $ROOT && rm -rf .build && python3 tools/build_fpk.py --out dist"
