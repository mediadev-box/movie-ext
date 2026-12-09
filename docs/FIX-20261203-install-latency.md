---
AIGC:
    Label: "1"
    ContentProducer: 001191440300708461136T1XGW3
    ProduceID: 07b910fb4922b401421831ff06eee70c_033a410bef1111f1a20652540072b1e8
    ReservedCode1: IrzkawEfKO/cYKnP5q3asHAIq+31sr7lQyIZcqHLvroPeHBE1WPoaeA78FPLNV+1LOzbfvMR+MbjsrK2lJWqPKSjlmS4LH4yMpJUT/n234EtCVtBtcJPXjnq5fFcWrmNzROv3Nig2NxV5vzM2FdpTcxisFWxkKnHz5jd4sambL+o4Dam3NIcTNNAMEE=
    ContentPropagator: 001191440300708461136T1XGW3
    PropagateID: 07b910fb4922b401421831ff06eee70c_033a410bef1111f1a20652540072b1e8
    ReservedCode2: IrzkawEfKO/cYKnP5q3asHAIq+31sr7lQyIZcqHLvroPeHBE1WPoaeA78FPLNV+1LOzbfvMR+MbjsrK2lJWqPKSjlmS4LH4yMpJUT/n234EtCVtBtcJPXjnq5fFcWrmNzROv3Nig2NxV5vzM2FdpTcxisFWxkKnHz5jd4sambL+o4Dam3NIcTNNAMEE=
---

# 安装提示延迟修复（2026-12-03，v1.4.9）

## 现象

应用中心安装/升级 `movie-ext-*.fpk` 时，点击安装后要等几秒才出现结果提示。

## 根因（两处，叠加）

1. **固定 6 秒硬等待**：`deploy/install.sh` 在 `systemctl restart movie-ext.service` 之后写死 `sleep 6`，再判断 `is-active` 输出 `[OK]`。`cmd/install_callback` 与 `cmd/upgrade_callback` 都以
   `bash deploy/install.sh >> "${FNMEDIA_LOG}" 2>&1` 调用它，脚本返回前应用中心不会弹出安装结果，因此每次安装/升级都被拖满 6 秒。

2. **包体虚高**：`backup/` 目录未进打包排除清单，`app.tgz` 里混入 3056 个文件 / 约 220MB 未压缩内容
   （`kernel-hongguo-1.3.5-withnode-20261202` 的带 node 全量副本、`drpy_rollback_20261202_203623`），
   使 FPK 达 89.4MB / 3398 成员。应用中心落盘前需先上传并解包整包，这一步本身就要数秒。

## 修复

| 位置 | 改动 |
| --- | --- |
| `deploy/install.sh` | 删除 `sleep 6`，改为轮询就绪：服务 `active` 且接管 socket（`${TRIM_APPDEST}` / 应用根 / `target` 下的 `movie-ext.sock`）出现即返回，冷启动通常 0.2~1s；异常时最多 20s（100 × 0.2s）再判失败 |
| `tools/build_fpk.py` | `EXCLUDE_DIRS` 增加 `backup`、`.pytest_cache` |
| `packaging/fpk/build.sh` | rsync 增加 `--exclude='backup/'`、`--exclude='.pytest_cache/'` |

## 效果

| 指标 | 修复前 | 修复后 |
| --- | --- | --- |
| 项目树文件数 | 3392 | 331 |
| `app.tgz` | 89.5 MB / 3398 成员 | 25.7 MB / 337 成员 |
| FPK 体积 | 89.4 MB | 26.0 MB |
| 安装结果提示固定等待 | 6s | 就绪即返回（通常 <1s，上限 20s） |

## 兼容与风险

- 运行时内核备份路径不变：仍优先 `@appdata/movie-ext/backup`，回退 `repo/backup`；后者由 `proxy/kernel_updater.py` 在需要时自行创建，不依赖分发内容。
- 判断标准不放宽：仍要求服务真正 `active` 才输出 `[OK]`；服务崩溃时 20s 后按原逻辑报错退出。
- 未改动播放链路、接管策略与内核内容。

## 回滚

`git checkout -- deploy/install.sh tools/build_fpk.py packaging/fpk/build.sh` 后重编；或直接安装上一版 1.4.8 包。

## 验证

- 本机重编 `python tools\build_fpk.py --out dist` 通过，包内 `repo/deploy/install.sh` 无 `sleep 6`、含轮询逻辑；`repo/VERSION=1.4.9`；`app.tgz` 内含 `repo/`、`ui/`、`config/`，`repo/backup` 已不存在。
- 待用户安装 1.4.9 实测确认端到端提示延迟。
*（内容由AI生成，仅供参考）*
