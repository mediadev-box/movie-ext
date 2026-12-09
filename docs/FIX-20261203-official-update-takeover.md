---
AIGC:
    Label: "1"
    ContentProducer: 001191440300708461136T1XGW3
    ProduceID: 07b910fb4922b401421831ff06eee70c_c12bbfb7ef1311f1a20652540072b1e8
    ReservedCode1: BETNw1p9oTYqamBCDSDpnSRBKiyA4gVLSW28AKL0t7RljxLJrLEE0cXBveckANGxOlxNaYW4P2aeiSytNiPEcLqFV8F7aEyDc1mYdjKPUzeA0hw2H4JKVEVuHEJyKOtcLMDNkX6h10qpXLUOLY0i2NVAzKnVucdcJCvgfZiru+bQGds5RvVIddaAqkg=
    ContentPropagator: 001191440300708461136T1XGW3
    PropagateID: 07b910fb4922b401421831ff06eee70c_c12bbfb7ef1311f1a20652540072b1e8
    ReservedCode2: BETNw1p9oTYqamBCDSDpnSRBKiyA4gVLSW28AKL0t7RljxLJrLEE0cXBveckANGxOlxNaYW4P2aeiSytNiPEcLqFV8F7aEyDc1mYdjKPUzeA0hw2H4JKVEVuHEJyKOtcLMDNkX6h10qpXLUOLY0i2NVAzKnVucdcJCvgfZiru+bQGds5RvVIddaAqkg=
---

# 事故复盘：官方影视更新后接管失效并陷入重启循环（v1.4.10 修复）

- 发生时间：2026-12-03 19:56 ~ 20:08
- 故障机器：测试机 `192.168.10.113`（fnOS，x86_64，主机名 `ceshi`）
- 触发事件：应用中心把官方影视 `trim.media` 整包更新到 0.9.9
- 影响：扩展接管失效，`/var/run/trim_media.sock` 路径消失，在线资源与管理台全部不可用，`movie-ext.service` 每 10s 重启一次
- 修复版本：v1.4.10

## 一、时间线

| 时间 | 事件 |
| --- | --- |
| 19:27:36 | 扩展接管成功：`/var/run/trim_media.sock` → 本代理，官方移至 `/var/run/trim_media_upstream.sock` |
| 19:56:41~42 | 官方影视整包更新（`trim-media` 二进制 72.9MB，mtime 19:56:42） |
| 19:56:32 | 官方旧进程退出，`shutting down unix-socket-server (socket: /var/run/trim_media.sock)`，按路径删掉了当时由扩展占位的 socket |
| 19:56:49 | 官方新进程重建 `/var/run/trim_media.sock`（inode 3497） |
| 20:02:41 | 扩展被停止，`supervise.py` 在清理段无条件 `TARGET.unlink()`，把官方刚重建的 socket 删掉 |
| 20:02:42 | 日志 `[fnmedia] 回滚中止：upstream 非官方 None None`（upstream 是 16:15 的孤儿文件，无人持有） |
| 20:02 起 | 每次启动预检失败：`target 非官方且 upstream 存在` → `回滚中止` → `target 不是已验证的 trim-media` → `status=2/INVALIDARGUMENT`，`RestartSec=10` 循环，`NRestarts` 涨到 19 |
| 20:08 | 人工恢复：停循环、删孤儿 upstream、`appcenter-cli start trim.media` 拉起官方、启动扩展，接管恢复正常 |

## 二、根因

1. **退出误删**：清理段只判断 `TARGET.exists()` 就 unlink，不校验这份 socket 是不是自己换进去的。官方更新时已把 target 换成自己的新 socket，扩展一停就把它删了，路径从此消失。
2. **孤儿 upstream 短路**：`wait_official()` 一见 `UPSTREAM.exists()` 立刻返回，不检查是否真有存活进程持有。旧孤儿文件让"等待官方 180s"的预算完全失效，预检瞬间失败。
3. **回滚中止不清理**：`rollback()` 只在 `peer(UPSTREAM)` 为官方时才搬回，遇到无人持有的 upstream 只打印一行日志，死文件一直留着卡住下一次接管。
4. **运行期无归属校验**：接管成功后不再检查 target，官方重启/更新把路径删掉重建后，扩展的监听变成"无路径孤儿"，收不到任何流量却毫无感知——这才是"必须人工介入"的根源。

## 三、修复（`proxy/supervise.py`）

| 位置 | 改动 |
| --- | --- |
| 新增 `sock_inode()` | 取 socket 路径 `st_ino`，作为"这份 socket 是不是我的"的唯一凭据 |
| 新增 `drop_orphan_upstream()` | upstream 存在但无存活进程持有时直接清理；被非官方进程占用时保留并记日志 |
| `wait_official()` | 去掉 `UPSTREAM.exists()` 短路；首次发现 target 非官方时清理一次孤儿 upstream，再按预算等待官方就绪 |
| `rollback()` | 仅当 target 缺失时处理 upstream：官方持有则搬回；无人持有则 unlink；target 已被官方重建则完全不碰 |
| 新增 `takeover_lost()` / `guard_budget_ok()` | 常驻期校验 target inode；`GUARD_INTERVAL=10s` 巡检，`GUARD_WINDOW=600s` 内最多 `GUARD_MAX_RESTARTS=20` 次主动重夺 |
| `main()` 常驻循环 | 检到失守 → 记日志 → 限流通过则以 `guarded_restart=True` break，函数返回 `3`，交给 `Restart=on-failure` 重新完整接管 |
| `finally` 清理段 | 只删 `sock_inode(TARGET) == own_ino` 的那份；inode 变了说明已被官方重建，跳过删除 |

## 四、验证

1. **单元测试**：`tests/test_supervise_guard.py` 8 项 + `tests/test_takeover_control.py` 5 项 → `13 passed`。
2. **现场恢复**：官方由 `appcenter-cli start trim.media` 拉起并重建 socket，扩展 `接管成功`，红果内核 `http://127.0.0.1:8788` 就绪。
3. **路由探针**（unix socket）：`/app/movie-ext/` 200、`/v/api/v1/item/list` 200、`/v/api/v1/mediadb/sum` 200。
4. **故障演练**：`kill -TERM` 官方进程模拟官方重启 →
   - 20:15:35 `检测到接管失守（/var/run/trim_media.sock 路径已消失），请求重新接管`
   - 20:15:36 `清理孤儿 upstream（无存活进程持有）`
   - 20:15:46 systemd 重新拉起，20:15:47 `接管成功`
   全程无人工介入，也不再出现 `回滚中止` 与 `status=2` 循环。

## 五、回滚方式

测试机保留了覆盖前的旧文件 `/usr/local/apps/@appcenter/movie-ext/repo/proxy/supervise.py.bak.1.4.6`，需要退版时：

```bash
sudo cp /usr/local/apps/@appcenter/movie-ext/repo/proxy/supervise.py.bak.1.4.6 \
        /usr/local/apps/@appcenter/movie-ext/repo/proxy/supervise.py
sudo systemctl restart movie-ext
```

## 六、遗留事项

- 应用中心 `install-fpk` 对已安装的同名应用只回 `Application [movie-ext] is installed.`，不覆盖 `repo/`（测试机 `repo/VERSION` 仍为 1.4.6）。现场验证走的是"覆盖 `proxy/supervise.py` + 重启服务"，v1.4.10 正式包需在应用中心走升级通道安装，或卸载重装。
- 官方更新时在无路径锁的情况下按路径操作 socket，双方都会按路径删除。本次只保证扩展侧不再误删官方 socket；官方侧行为无法约束，故保留运行期守卫作为兜底。
*（内容由AI生成，仅供参考）*
