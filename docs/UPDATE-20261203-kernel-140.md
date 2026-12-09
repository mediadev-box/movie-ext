---
AIGC:
    Label: "1"
    ContentProducer: 001191440300708461136T1XGW3
    ProduceID: 07b910fb4922b401421831ff06eee70c_ede13fdeef0e11f1a20652540072b1e8
    ReservedCode1: 7+YCAGLDnW5m6fqNgmIDq6ok7tVj+y/FCYyccokffpULVp+bwIcZ2W1YgNeYKsDIA8WzGQSwJ0y1S8n/bbYosFiaMP6hOL3kVJ3xlxTv/nmhTRe9Gwy3fuYS8JHY2jbBBwRfDLPKYJxFRJlujXVpbmIp7WmgbUgRQwCQlzqM11qKbA6DLr+qgkvCKjg=
    ContentPropagator: 001191440300708461136T1XGW3
    PropagateID: 07b910fb4922b401421831ff06eee70c_ede13fdeef0e11f1a20652540072b1e8
    ReservedCode2: 7+YCAGLDnW5m6fqNgmIDq6ok7tVj+y/FCYyccokffpULVp+bwIcZ2W1YgNeYKsDIA8WzGQSwJ0y1S8n/bbYosFiaMP6hOL3kVJ3xlxTv/nmhTRe9Gwy3fuYS8JHY2jbBBwRfDLPKYJxFRJlujXVpbmIp7WmgbUgRQwCQlzqM11qKbA6DLr+qgkvCKjg=
---

# 内置红果内核升级到 1.4.0（2026-12-03）

## 背景

上游 `sunnysky123/hongguo-web` 于 2026-12-03 发布 Release `v1.4.0`，相对 `v1.3.5` 修复了剧集详情获取失败。扩展内置内核此前停留在 1.3.5，本次同步升级并随 v1.4.8 打包。

## 版本基线（升级前）

| 位置 | 内核版本 | 扩展版本 |
|---|---|---|
| 开发源码 `D:\fnOS\fnmedia-ext\kernel\hongguo` | 1.3.5 | 1.4.7 |
| 产物 `dist\movie-ext-1.4.7.fpk`（`repo/kernel/hongguo`） | 1.3.5 | 1.4.7 |
| 测试机 192.168.10.113 `/usr/local/apps/@appcenter/movie-ext` | 1.3.5 | 1.4.6 |
| 上游最新 Release | v1.4.0 | — |

开发树内核与上游 1.3.5 纯代码包逐文件 sha256 一致，唯一差异为本地 `server/config/apikeys.json`。

## 上游包选择

- Release 资产共 7 个，按运行时口径取 `hongguo-web-1.4.0-Linux-x64.zip`（纯代码 67,578,005 B，sha256 `427272435ebf78c8597c05b3b1f801b4f9b796aae240a83f67a371a6d7802802`）。
- 与 `proxy/kernel_updater.py::_pick_asset` 的选择逻辑一致：优先不带内置 Node 的纯代码包，运行时统一走应用中心 nodejs；包内 `node/` 已剥离。
- 未取 `-Linux-x64-node24.zip`：内置 Node24 与应用中心 nodejs_v22 口径冲突。

## v1.3.5 → v1.4.0 实际变更（去 node 后比对）

- 修改 5 个：`README.md`、`package.json`、`server/src/selftest.js`、`server/src/service/client.js`、`平台说明.txt`
- 删除 1 个：`server/src/service/web-source.js`
- 未变：`server/config/config.json`、`server/config/apikeys.json`、`web/*`、`scripts/*`、`server/src` 其余文件

## 执行内容

1. 旧内核整目录备份至会话 temp `kernel-hongguo-1.3.5-backup`（41 个文件）。
2. `server/src/service/web-source.js` 移出内核目录（保留在备份区，未物理删除）。
3. 覆盖上述 5 个变更文件；`server/config/apikeys.json` 保持不动。
4. `VERSION` 1.4.7 → 1.4.8，`CHANGELOG.md` 新增 v1.4.8 段。
5. 重新编译 FPK。

## 核验结果

- `node server/src/main.js --version` → `hongguo-api 1.4.0`
- `node server/src/main.js --selftest` → 244/244 全部通过
- 内核目录（去 node）与上游 1.4.0 比对：本地独有仅 `server/config/apikeys.json`，无缺失、无内容差异
- 运行时环境显示：Node v22.12.0、上游 host `api5-normal-sinfonlinea.fqnovel.com`、纯代码签名（PureSign）正常

## 回滚方式

将备份目录 `kernel-hongguo-1.3.5-backup` 内容覆盖回 `kernel\hongguo`，并把 `web-source.js.removed` 还原为 `server/src/service/web-source.js`，`VERSION` 回退 1.4.7 后重编即可。
*（内容由AI生成，仅供参考）*
