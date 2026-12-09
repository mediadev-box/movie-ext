---
AIGC:
    Label: "1"
    ContentProducer: 001191440300708461136T1XGW3
    ProduceID: 07b910fb4922b401421831ff06eee70c_7208da24ec2d11f1961f525400f8a581
    ReservedCode1: hmohNH1EVG/NtYtc7vd314B5MaiZESUevAJpdNs0yJTPFAsA7/FHt8mvF+SSr+RMZLkQbEtovxMlTZ7eq2PrnnXVVbxcDRC9ppowC3DLq00cqcBxF3NMn6q959peVYTMOzDDdDS2PDRaZ/UgDoJ53fx6ZnSE/j2/a5wEwX6YTj3DF8y4aDudbcI8NoQ=
    ContentPropagator: 001191440300708461136T1XGW3
    PropagateID: 07b910fb4922b401421831ff06eee70c_7208da24ec2d11f1961f525400f8a581
    ReservedCode2: hmohNH1EVG/NtYtc7vd314B5MaiZESUevAJpdNs0yJTPFAsA7/FHt8mvF+SSr+RMZLkQbEtovxMlTZ7eq2PrnnXVVbxcDRC9ppowC3DLq00cqcBxF3NMn6q959peVYTMOzDDdDS2PDRaZ/UgDoJ53fx6ZnSE/j2/a5wEwX6YTj3DF8y4aDudbcI8NoQ=
---

# 更新日志

本文件记录 fnmedia-ext（飞牛影视在线扩展）每个公开版本的更新内容，最新版本在最前。

## v1.4.147

- **转码命令的「断线重连」参数只对 http(s) 源生效**。`-reconnect` 是 HTTP 协议
  私有选项，源是本地文件时会报 `Option reconnect not found.` 并直接退出，转码
  一路都起不来（诊断/离线预热这类拿本地样本跑的场景会全废）。现在按 URL
  前缀判断，http(s) 才加。
- **补上两个一直被环境遮住的测试**。转码端到端用例以前在没装 ffmpeg 的机器上
  直接跳过，在 Linux 上真跑起来才发现：一是上面的 reconnect 问题；二是清单断言
  没等第二片（`ensure_session` 首片就返回，第二片要再等一个切片时长），现在
  改成轮询等待。红果卡片形态用例原来读管理台「画质偏好」，机器上勾了「优先
  H.264」就会变成 HLS 断言失败，现在显式指定档位。
- **测试收尾不再因 Windows 临时目录非空而假失败**。T4 用例的临时目录在收尾
  时偶尔还有后台写入，Windows 会报「目录不是空的」，现在清理容错。

> 更早版本（v0.1.2 – v1.4.146，共 181 个版本）的记录已归档，不再在本文档中列出。

