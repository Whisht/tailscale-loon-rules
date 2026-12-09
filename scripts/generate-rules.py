#!/usr/bin/env python3
"""从 Tailscale 官方 DERP map 生成 Loon 规则订阅文件。

用途：官方 DERP 节点的主机名（derp1f.tailscale.com 等）和 IP 会随时间变化，
本脚本把它们转换成 Loon 规则订阅，避免手工维护 93 个节点。

生成的文件是规则订阅格式，不含策略列：策略由 Loon 配置的 [Remote Rule]
段用 policy= 指定，因此同一份文件可被任意策略组使用。

运行方法：
    python3 scripts/generate-rules.py                 # 生成 rules/ 下全部文件
    python3 scripts/generate-rules.py --check         # 只校验，不写文件

依赖：Python 3 标准库（urllib、json），无第三方包。
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

DERPMAP_URL = "https://controlplane.tailscale.com/derpmap/default"

REPO_ROOT = Path(__file__).resolve().parent.parent
RULES_DIR = REPO_ROOT / "rules"
REPO_URL = "https://github.com/Whisht/tailscale-loon-rules"
AUTHOR = "Whisht"

# Surge 与 Shadowrocket 的模块文件。两者规则语法同源，共用一份内容。
MODULE_PATH = REPO_ROOT / "surge" / "Tailscale.sgmodule"
MODULE_POLICY = "PROXY"

DERP_HOST_RE = re.compile(r"^derp\d+[a-z]*\.tailscale\.com$")

DIRECT_DOMAINS = [
    "controlplane.tailscale.com",
    "login.tailscale.com",
    "api.tailscale.com",
    "pkgs.tailscale.com",
    "log.tailscale.com",
    "derp.tailscale.com",
]

DIRECT_SUFFIXES = [
    "ts.net",
]

DIRECT_CIDRS = [
    "100.64.0.0/10",
    "fd7a:115c:a1e0::/48",
]

DIRECT_PORTS = [
    3478,
    41641,
]


def render_header(name: str, counts: dict[str, int]) -> list[str]:
    """生成与 blackmatrix7 风格一致的订阅文件头。

    不含策略列：策略由 Loon 配置的 [Remote Rule] 段用 policy= 指定。
    """
    total = sum(counts.values())
    lines = [
        f"# NAME: {name}",
        f"# AUTHOR: {AUTHOR}",
        f"# REPO: {REPO_URL}",
        f"# SOURCE: {DERPMAP_URL}",
    ]
    lines.extend(
        f"# {rule_type}: {count}" for rule_type, count in counts.items() if count
    )
    lines.append(f"# TOTAL: {total}")
    return lines


def fetch_derpmap(url: str, timeout: int = 30) -> dict:
    """下载官方 DERP map。"""
    request = urllib.request.Request(url, headers={"User-Agent": "tailscale-loon-rules"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def collect_nodes(derpmap: dict) -> tuple[list[str], list[str], list[str], int]:
    """从 DERP map 提取官方节点的主机名、IPv4、IPv6 和区域数量。"""
    regions = derpmap.get("Regions") or {}
    hosts: set[str] = set()
    ipv4: set[str] = set()
    ipv6: set[str] = set()

    for region in regions.values():
        for node in region.get("Nodes") or []:
            hostname = node.get("HostName")
            if not hostname or not DERP_HOST_RE.match(hostname):
                continue
            hosts.add(hostname)
            for key, bucket in (("IPv4", ipv4), ("IPv6", ipv6)):
                value = node.get(key)
                if not value:
                    continue
                try:
                    ipaddress.ip_address(value)
                except ValueError:
                    continue
                bucket.add(value)

    return sorted(hosts), sorted(ipv4), sorted(ipv6), len(regions)


def render_derp_hosts(hosts: list[str]) -> str:
    """生成官方 DERP 域名规则。

    官方主机名形如 derp1f.tailscale.com，其后缀是 tailscale.com 而非
    derp.tailscale.com，因此 DOMAIN-SUFFIX,derp.tailscale.com 匹配不到它们，
    必须逐条列出。
    """
    lines = render_header("Tailscale DERP Hosts", {"DOMAIN": len(hosts)})
    lines.extend(f"DOMAIN,{host}" for host in hosts)
    lines.append("")
    return "\n".join(lines)


def render_derp_ips(ipv4: list[str], ipv6: list[str]) -> str:
    """生成官方 DERP IP 规则。

    仅在 Loon 未做 DNS 解析或客户端直接按 IP 拨号时才会命中，
    因此与域名规则并存，作为兜底。
    """
    lines = render_header(
        "Tailscale DERP IPs",
        {"IP-CIDR": len(ipv4), "IP-CIDR6": len(ipv6)},
    )
    lines.extend(f"IP-CIDR,{ip}/32,no-resolve" for ip in ipv4)
    lines.extend(f"IP-CIDR6,{ip}/128,no-resolve" for ip in ipv6)
    lines.append("")
    return "\n".join(lines)


def render_direct() -> str:
    """生成必须直连的规则。

    控制面走代理会导致节点掉线或登录异常；Tailscale 内网地址段和
    STUN、打洞端口被代理接管会导致设备间通信中断。
    """
    counts = {
        "DOMAIN": len(DIRECT_DOMAINS),
        "DOMAIN-SUFFIX": len(DIRECT_SUFFIXES),
        "IP-CIDR": sum(1 for cidr in DIRECT_CIDRS if ":" not in cidr),
        "IP-CIDR6": sum(1 for cidr in DIRECT_CIDRS if ":" in cidr),
        "DST-PORT": len(DIRECT_PORTS),
    }
    lines = render_header("Tailscale Direct", counts)
    lines.extend(f"DOMAIN,{domain}" for domain in DIRECT_DOMAINS)
    lines.extend(f"DOMAIN-SUFFIX,{suffix}" for suffix in DIRECT_SUFFIXES)
    for cidr in DIRECT_CIDRS:
        rule = "IP-CIDR6" if ":" in cidr else "IP-CIDR"
        lines.append(f"{rule},{cidr},no-resolve")
    lines.extend(f"DST-PORT,{port}" for port in DIRECT_PORTS)
    lines.append("")
    return "\n".join(lines)


def render_module(hosts: list[str], ipv4: list[str], ipv6: list[str]) -> str:
    """生成 Surge / Shadowrocket 模块。

    与 Loon 订阅的差别：
    - 模块规则只能插入到规则列表顶部，因此直连规则必须写在 DERP 规则之前，
      否则控制面会被后面的 PROXY 规则抢先匹配。
    - Surge 模块的规则可以引用 profile 中已存在的策略，策略名可由用户改成
      自己的策略组；这里用内置的 PROXY 作默认值。
    - Shadowrocket 使用同一套规则语法，可直接复用本文件。
    """
    lines = [
        "#!name=Tailscale 规则",
        "#!desc=官方 DERP 中继走代理，控制面、STUN 与打洞流量直连。"
        "解决代理与 Tailscale 共存时控制面掉线、设备间通信中断的问题。",
        f"#!author={AUTHOR}",
        f"#!homepage={REPO_URL}",
        "",
        "# 本文件由 scripts/generate-rules.py 生成，请勿手工编辑。",
        "# 规则只能插入到规则列表顶部，顺序不可颠倒：",
        "#   先直连（控制面、STUN、打洞），后 DERP（走代理）。",
        "# 把 PROXY 改成你 profile 里实际存在的策略组名。",
        "",
        "[Rule]",
        "# 控制面与基础服务：走代理会导致节点掉线或登录异常。",
    ]
    lines.extend(f"DOMAIN,{domain},DIRECT" for domain in DIRECT_DOMAINS)
    lines.append("")
    lines.append("# tailnet 内部域名。")
    lines.extend(f"DOMAIN-SUFFIX,{suffix},DIRECT" for suffix in DIRECT_SUFFIXES)
    lines.append("")
    lines.append("# Tailscale 内网地址段：被代理接管会导致设备间通信中断。")
    for cidr in DIRECT_CIDRS:
        rule = "IP-CIDR6" if ":" in cidr else "IP-CIDR"
        lines.append(f"{rule},{cidr},DIRECT,no-resolve")
    lines.append("")
    lines.append("# STUN 与打洞端口：UDP 不走代理，走代理只会让打洞失败。")
    lines.extend(f"DST-PORT,{port},DIRECT" for port in DIRECT_PORTS)
    lines.append("")
    lines.append("# 官方 DERP 节点走代理。")
    lines.append(
        "# 官方主机名形如 derp1f.tailscale.com，后缀是 tailscale.com 而非 "
        "derp.tailscale.com，"
    )
    lines.append("# 因此 DOMAIN-SUFFIX,derp.tailscale.com 匹配不到任何真实节点。")
    lines.extend(f"DOMAIN,{host},{MODULE_POLICY}" for host in hosts)
    lines.append("")
    lines.append("# 官方 DERP 节点 IP 兜底：仅在 DNS 解析被绕过时命中。")
    lines.extend(f"IP-CIDR,{ip}/32,{MODULE_POLICY},no-resolve" for ip in ipv4)
    lines.extend(f"IP-CIDR6,{ip}/128,{MODULE_POLICY},no-resolve" for ip in ipv6)
    lines.append("")
    return "\n".join(lines)


def build_outputs() -> tuple[dict[str, str], str]:
    """生成全部规则文件内容和 Surge/Shadowrocket 模块内容。"""
    derpmap = fetch_derpmap(DERPMAP_URL)
    hosts, ipv4, ipv6, _ = collect_nodes(derpmap)
    if not hosts:
        raise SystemExit("未解析到任何官方 DERP 节点，DERP map 结构可能已变化")

    outputs = {
        "tailscale-direct.list": render_direct(),
        "tailscale-derp-hosts.list": render_derp_hosts(hosts),
        "tailscale-derp-ips.list": render_derp_ips(ipv4, ipv6),
    }
    return outputs, render_module(hosts, ipv4, ipv6)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check",
        action="store_true",
        help="只校验生成结果是否与仓库内文件一致，不写入",
    )
    args = parser.parse_args()

    try:
        outputs, module = build_outputs()
    except urllib.error.URLError as error:
        print(f"下载 DERP map 失败：{error}", file=sys.stderr)
        return 1

    RULES_DIR.mkdir(parents=True, exist_ok=True)
    stale = False
    for name, content in outputs.items():
        path = RULES_DIR / name
        if args.check:
            current = path.read_text(encoding="utf-8") if path.exists() else ""
            if current != content:
                print(f"需要更新：{path}", file=sys.stderr)
                stale = True
            continue
        path.write_text(content, encoding="utf-8")
        print(f"已生成 {path.relative_to(REPO_ROOT)}")

    if args.check:
        current = MODULE_PATH.read_text(encoding="utf-8") if MODULE_PATH.exists() else ""
        if current != module:
            print(f"需要更新：{MODULE_PATH}", file=sys.stderr)
            stale = True
    else:
        MODULE_PATH.parent.mkdir(parents=True, exist_ok=True)
        MODULE_PATH.write_text(module, encoding="utf-8")
        print(f"已生成 {MODULE_PATH.relative_to(REPO_ROOT)}")

    if args.check and stale:
        print("规则文件与官方 DERP map 不一致，请运行生成脚本。", file=sys.stderr)
        return 1
    if args.check:
        print("规则文件与官方 DERP map 一致。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
