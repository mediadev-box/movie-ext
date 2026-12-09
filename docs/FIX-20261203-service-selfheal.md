---
AIGC:
    Label: "1"
    ContentProducer: 001191440300708461136T1XGW3
    ProduceID: 07b910fb4922b401421831ff06eee70c_a448b086ef0d11f1961f525400f8a581
    ReservedCode1: 5pf1li68HfDLLv48StKtdg5DnX3GnCPHZs+h+xbl3yWhNUlWpm1Wyr2a74YQUj9lmSnN8d3kdAAwA8jNDvhTQ++mBdyn8rqb34Wp0yLski41Y2nLaJhsnj70+h+uDGsUt3H0oRav/Fk8Jxxde/QlS+IQkZgyIVrhbrKgOiOUJ0TTtd5cfEX90nV9OOA=
    ContentPropagator: 001191440300708461136T1XGW3
    PropagateID: 07b910fb4922b401421831ff06eee70c_a448b086ef0d11f1961f525400f8a581
    ReservedCode2: 5pf1li68HfDLLv48StKtdg5DnX3GnCPHZs+h+xbl3yWhNUlWpm1Wyr2a74YQUj9lmSnN8d3kdAAwA8jNDvhTQ++mBdyn8rqb34Wp0yLski41Y2nLaJhsnj70+h+uDGsUt3H0oRav/Fk8Jxxde/QlS+IQkZgyIVrhbrKgOiOUJ0TTtd5cfEX90nV9OOA=
---

# 修复：插件被停止后无法自恢复（movie-ext 服务崩溃不自愈）

- 日期：2026-12-03
- 影响版本：1.4.6 及更早
- 修复版本：1.4.7
- 现场设备：飞牛 fnOS 测试机 192.168.10.113
- 结论：**未触碰播放策略**（仅改动 systemd 单元与 supervise 的启动/退出/预检逻辑）

## 一、BUG 现象

飞牛应用中心里 movie-ext 插件显示"已停止"，注入的在线资源在客户端消失；需要手动点"启动"才恢复。
故障出现时间不固定，此前现场日志显示发生过两次：

| 时间 | 事件 | 说明 |
| --- | --- | --- |
| 16:14:59 | `status=2/INVALIDARGUMENT` | 开机启动时官方 `trim-media` 尚未就绪，supervise 预检直接 `return 2` |
| 16:46:12 | `Deactivated successfully` + `APP_CRASH` | uvicorn 主进程段错误（`rc=-11`），supervise 正常 `exit 0` 收场 |
| 16:47:18 | `APP_STARTED` | 人工/应用中心重新启动 |

关键证据：

- 内核日志：`python[2769]: segfault at 0 ip 0000000000000000 sp ... error 14`
- supervise 日志：`[fnmedia] uvicorn 异常退出 rc=-11`
- `systemctl show movie-ext -p Restart` → `Restart=no`、`ExecMainStatus=0`、`Result=success`

## 二、根因（三条，按影响排序）

1. **崩溃后没有任何自恢复能力（主因）**
   - 单元 `Restart=no`：systemd 不会重启。
   - 更隐蔽的一点：uvicorn 段错误后，`supervise.py` 走完 `finally`（回收内核、回滚官方 socket）后 `return 0`，systemd 认为"正常结束"，即使写了 `Restart=on-failure` 也不会触发。所以只改 unit 不够，必须同时改退出码。
2. **开机竞态**
   - `ExecStartPre` 只等 `.venv/bin/python` 存在，不等官方 `/var/run/trim_media.sock` 就绪。
   - 官方 `trim-media` 起得慢时，`is_official()` 返回 False，supervise 直接 `return 2` → 启动失败、应用中心显示已停止。
3. **uvicorn 段错误本身（尚未最终定位）**
   - 崩溃前 Android 客户端存在高并发请求（`season/list` 单请求 4481ms、连续 `play/info`、`media/p`）。
   - 现场无 core dump，`PYTHONFAULTHANDLER` 未开启，Python 层无栈可查。

## 三、本次修复

### 3.1 `deploy/movie-ext.service.in`（现场 `/etc/systemd/system/movie-ext.service`）

| 项 | 修改前 | 修改后 |
| --- | --- | --- |
| 启动频率限制 | （默认） | `StartLimitIntervalSec=0` |
| 重启策略 | `Restart=no` | `Restart=on-failure` |
| 重启间隔 | 无 | `RestartSec=10` |
| 段错误栈 | 无 | `Environment=PYTHONFAULTHANDLER=1` |
| 等官方就绪上限 | 无 | `Environment=FNMEDIA_OFFICIAL_WAIT=180` |

`Restart=on-failure` 而非 `always`：`systemctl stop` 走 SIGTERM，supervise 返回 0，不会触发重启；只有崩溃（非 0）才重启，避免"想停停不掉"。

### 3.2 `proxy/supervise.py`

1. 新增 `wait_official()`：预检阶段轮询等待官方 `trim-media` 就绪，默认 180s 预算（`FNMEDIA_OFFICIAL_WAIT`，0 表示恢复旧的一次性校验行为），不再"一次失败即退出"。
2. `main()` 预检改为先 `wait_official()`；若 `target` 非官方且存在 `upstream` 残留（上次异常退出遗留），先 `rollback()` 还原官方 socket 再重试等待，避免残留状态导致反复启动失败。
3. 主循环记录 `crash_rc`：uvicorn 异常退出时，`finally` 完成清场（回收内核、回滚官方 socket）后返回非 0 —— 被信号杀死返回 `128+signo`（段错误即 139），便于 `systemctl status` 直接看出；普通异常退出返回 1。
4. 正常 `stop`（`stopping` 置位）仍返回 0，行为不变。

## 四、现场验证（测试机 192.168.10.113，全部实测通过）

| # | 场景 | 操作 | 结果 |
| --- | --- | --- | --- |
| 1 | 崩溃自恢复 | `kill -SEGV <uvicorn pid>` 模拟段错误 | `rc=-11` → 回滚官方 socket → `ExecMainStatus=139` → 10s 后 systemd 自动拉起（`NRestarts=1`）→ 重新接管 → `healthz` 返回 `{"ok":true}` |
| 2 | 正常停止 | `systemctl stop movie-ext` | `Result=success`、`ExecMainStatus=0`、不重启；`/var/run/trim_media.sock` 归还官方、`upstream` 已清理 |
| 3 | 停止后重启 | `systemctl start movie-ext` | active，接管成功，`healthz` = `{"ok":true}` |
| 4 | 启动等待逻辑单测 | 隔离 `UPSTREAM` 后 monkeypatch `is_official` | 立即就绪 0 次等待；第 4 次就绪等待 3.01s 后返回 True；始终未就绪按预算 3s 超时返回 False；预算 0 退回旧行为 |

备份：现场原文件已留存
`/usr/local/apps/@appcenter/movie-ext/repo/proxy/supervise.py.bak_20261203_192446`、
`/etc/systemd/system/movie-ext.service.bak_20261203_192446`。

## 五、回滚方式

```sh
sudo cp -a /usr/local/apps/@appcenter/movie-ext/repo/proxy/supervise.py.bak_20261203_192446 \
  /usr/local/apps/@appcenter/movie-ext/repo/proxy/supervise.py
sudo cp -a /etc/systemd/system/movie-ext.service.bak_20261203_192446 \
  /etc/systemd/system/movie-ext.service
sudo systemctl daemon-reload && sudo systemctl restart movie-ext
```

## 六、遗留事项（P1）

- 段错误本身未定位。已开启 `PYTHONFAULTHANDLER=1`，下次崩溃会在 journal 打出 Python 调用栈；若仍无栈，需开启 coredump（`systemd-coredump` / `kernel.core_pattern`）后复现。
- 复现方向：Android 客户端高并发 `season/list` + 连续 `play/info` + `media/p` 压测。
- `StartLimitIntervalSec=0` 为无限重试；若将来出现"启动即崩"的死循环，需要改为有限重试（如 5 分钟内 5 次）并上报应用中心。
*（内容由AI生成，仅供参考）*
