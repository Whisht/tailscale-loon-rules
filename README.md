# tailscale-loon-rules

让 Tailscale 的官方 DERP 中继走 Loon 代理，同时保证控制面、STUN 和打洞流量直连的 Loon 规则订阅。

## 解决什么问题

Tailscale 客户端连官方 DERP 用 TCP 443，STUN 打洞用 UDP 3478。在需要代理才能访问境外网络的环
境下，把 DERP 流量交给代理可以显著降低延迟；但控制面、STUN 和 Tailscale 内网地址段一旦被代理
接管，会出现节点掉线、登录异常、设备间通信中断。

本仓库把这些规则分成三个订阅文件，并提供脚本从官方 DERP map 自动生成节点列表。

## 规则文件

| 文件 | 作用 |
| --- | --- |
| `rules/tailscale-direct.list` | 控制面、tailnet 域名、内网地址段、STUN 与打洞端口 |
| `rules/tailscale-derp-hosts.list` | 官方 DERP 节点域名（93 个） |
| `rules/tailscale-derp-ips.list` | 官方 DERP 节点 IP 兜底（93 个 IPv4 + 93 个 IPv6） |
| `surge/Tailscale.sgmodule` | Surge / Shadowrocket 模块，同一份规则 |

`rules/tailscale-custom-derp.list` 是自建中继的示例，需要你按实际情况修改。

## 使用方法

规则文件是订阅格式，**不含策略列**。策略在 Loon 配置的 `[Remote Rule]` 段用 `policy=` 指定，
因此同一份文件可配合任意策略组使用，你也可以随时改策略而不需要动仓库。

```
[Remote Rule]
https://raw.githubusercontent.com/Whisht/tailscale-loon-rules/main/rules/tailscale-direct.list, policy=DIRECT, tag=TailscaleDirect, enabled=true
https://raw.githubusercontent.com/Whisht/tailscale-loon-rules/main/rules/tailscale-derp-hosts.list, policy=Available, tag=TailscaleDERP, enabled=true
https://raw.githubusercontent.com/Whisht/tailscale-loon-rules/main/rules/tailscale-derp-ips.list, policy=Available, tag=TailscaleDERPIP, enabled=true
```

`policy=` 按你的实际情况改：

- `tailscale-direct.list` 用 `DIRECT`，保证控制面和打洞流量直连
- 两个 DERP 文件用你的代理策略组，例如 `Available`、`HK`

自建中继在 `[Remote Rule]` 里同样用订阅方式添加，参考 `rules/tailscale-custom-derp.list`。

## Surge 与 Shadowrocket

`surge/Tailscale.sgmodule` 是同一套规则的模块版本，Surge 和 Shadowrocket 通用（两者规则语法
同源）。

安装方式：把文件内容粘贴到 Surge 的「模块」或 Shadowrocket 的「配置 → 模块」里，或用 URL
引用：

```
https://raw.githubusercontent.com/Whisht/tailscale-loon-rules/main/surge/Tailscale.sgmodule
```

与 Loon 订阅的两点差别：

- **策略写在规则行里**。模块规则可以引用 profile 中已存在的策略，默认用内置 `PROXY`，请改成
  你自己的策略组名。
- **规则只能插入到顶部**。Surge 官方文档明确说明模块的规则行只能插入到规则列表顶部，因此
  直连规则必须写在 DERP 规则之前，否则控制面会被后面的 `PROXY` 抢先匹配。文件里已按此顺序
  排列。

## 一个容易踩的坑

官方 DERP 的主机名形如 `derp1f.tailscale.com`、`derp10b.tailscale.com`，其后缀是
`tailscale.com`，**不是** `derp.tailscale.com`。因此：

```
# 错误：匹配不到任何官方 DERP 节点
DOMAIN-SUFFIX,derp.tailscale.com

# 正确：逐条列出
DOMAIN,derp1f.tailscale.com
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
python3 scripts/generate-rules.py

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
