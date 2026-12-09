# tailscale-loon-rules

让 Tailscale 的官方 DERP 中继走 Loon 代理，同时保证控制面、STUN 和打洞流量直连的 Loon 规则集。

## 解决什么问题

Tailscale 客户端连官方 DERP 用 TCP 443，STUN 打洞用 UDP 3478。在需要代理才能访问境外网络的环
境下，把 DERP 流量交给代理可以显著降低延迟；但控制面、STUN 和 Tailscale 内网地址段一旦被代理
接管，会出现节点掉线、登录异常、设备间通信中断。

本仓库把这些规则分成三个文件，并提供脚本从官方 DERP map 自动生成节点列表。

## 规则文件

| 文件 | 作用 | 策略 |
| --- | --- | --- |
| `rules/tailscale-direct.list` | 控制面、tailnet 域名、内网地址段、STUN 与打洞端口 | `DIRECT` |
| `rules/tailscale-derp-hosts.list` | 官方 DERP 节点域名（93 个） | 代理策略 |
| `rules/tailscale-derp-ips.list` | 官方 DERP 节点 IP 兜底（93 个） | 代理策略 |

`rules/tailscale-custom-derp.list` 是自建中继的示例，需要你按实际情况修改。

## 使用方法

在 Loon 配置的 `[Rule]` 段，把三个文件的内容按下列顺序粘贴到现有规则**之前**。Loon 按从上到下
首次匹配生效，顺序不可颠倒。

```
[Rule]
# 1. 必须直连的规则（含控制面）
<粘贴 rules/tailscale-direct.list 的规则行>

# 2. 自建中继（按需）
<粘贴 rules/tailscale-custom-derp.list 的规则行>

# 3. 官方 DERP 走代理
<粘贴 rules/tailscale-derp-hosts.list 的规则行>

# 4. 官方 DERP IP 兜底
<粘贴 rules/tailscale-derp-ips.list 的规则行>

# 5. 你原有的规则
GEOIP,cn,DIRECT
FINAL,HK
```

生成文件里的策略名默认是 `HK`，请全局替换成你配置中实际存在的策略名。

## 一个容易踩的坑

官方 DERP 的主机名形如 `derp1f.tailscale.com`、`derp10b.tailscale.com`，其后缀是
`tailscale.com`，**不是** `derp.tailscale.com`。因此：

```
# 错误：匹配不到任何官方 DERP 节点
DOMAIN-SUFFIX,derp.tailscale.com,HK

# 正确：逐条列出
DOMAIN,derp1f.tailscale.com,HK
```

`derp.tailscale.com` 只是 derper 的 `--hostname` 默认占位值，不是真实节点域名。

## 注意事项

**STUN 不走代理。** Tailscale 的 STUN 实现里没有任何代理支持，永远是裸 UDP 3478。因此
`DST-PORT,3478,DIRECT` 是必要的；代理本来也不转发 UDP，走代理只会让打洞失败。

**macOS 版 Tailscale 只读环境变量代理。** 它读取 `HTTPS_PROXY`、`HTTP_PROXY`、`NO_PROXY`，
不读系统网络设置。所以请依赖 Loon 的 TUN 模式按域名分流，不要指望修改系统代理设置生效。

**控制面必须直连。** `controlplane.tailscale.com` 走代理容易导致节点掉线或登录状态异常。

## 自动更新

`.github/workflows/update-derp.yml` 每天 03:17 UTC 从
`https://controlplane.tailscale.com/derpmap/default` 拉取最新节点列表并重新生成规则，有变化时自动
提交。也可在 Actions 页面手动触发。

本地手动生成或校验：

```
# 生成规则
python3 scripts/generate-rules.py --policy HK

# 只校验，不写文件
python3 scripts/generate-rules.py --check
```

脚本只依赖 Python 3 标准库。

## 验证

改完 Loon 配置后，在终端运行：

```
tailscale netcheck
```

关注三个指标：

- `UDP: true`：STUN 正常，打洞有希望
- `DERP latency` 中各 region 数值：走代理后应明显下降
- 自建中继的 region（如 `whi3sht`）是否出现在列表里

## 相关文档

- [Tailscale 自定义 DERP 服务器](https://tailscale.com/kb/1118/custom-derp-servers)
- [Tailscale DERP 服务器原理](https://tailscale.com/kb/1151/what-is-derp)
