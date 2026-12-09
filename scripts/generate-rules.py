#!/usr/bin/env python3
"""从 Tailscale 官方 DERP map 生成 Loon 规则文件。

用途：官方 DERP 节点的主机名（derp1f.tailscale.com 等）和 IP 会随时间变化，
本脚本把它们转换成 Loon 规则，避免手工维护 93 个节点。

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

HEADER = """# 由 scripts/generate-rules.py 生成，请勿手工编辑。
# 生成时间：{generated_at}
# 数据来源：{source}
# 官方 DERP 节点：{node_count} 个，区域 {region_count} 个
#
# 用法：在 Loon 配置的 [Rule] 段，把对应文件的内容粘贴到现有规则之前。
# 规则按从上到下首次匹配生效，顺序不可颠倒。
"""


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


def render_derp_hosts(hosts: list[str], policy: str, region_count: int) -> str:
    """生成官方 DERP 域名规则。

    官方主机名形如 derp1f.tailscale.com，其后缀是 tailscale.com 而非
    derp.tailscale.com，因此 DOMAIN-SUFFIX,derp.tailscale.com 匹配不到它们，
    必须逐条列出。
    """
    lines = [
        HEADER.format(
            generated_at="见 Git 提交时间",
            source=DERPMAP_URL,
            node_count=len(hosts),
            region_count=region_count,
        ).rstrip(),
        "",
        "# 官方 DERP 节点走代理策略。",
        f"# 把 {policy} 改成你配置里实际存在的策略名。",
        "",
    ]
    lines.extend(f"DOMAIN,{host},{policy}" for host in hosts)
    lines.append("")
    return "\n".join(lines)


def render_derp_ips(ipv4: list[str], ipv6: list[str], policy: str) -> str:
    """生成官方 DERP IP 规则。

    仅在 Loon 未做 DNS 解析或客户端直接按 IP 拨号时才会命中，
    因此与域名规则并存，作为兜底。
    """
    lines = [
        "# 官方 DERP 节点 IP 兜底规则。",
        "# 客户端正常情况下按域名连接；这些规则只在 DNS 解析被绕过时生效。",
        f"# 把 {policy} 改成你配置里实际存在的策略名。",
        "",
    ]
    lines.extend(f"IP-CIDR,{ip}/32,{policy},no-resolve" for ip in ipv4)
    lines.extend(f"IP-CIDR6,{ip}/128,{policy},no-resolve" for ip in ipv6)
    lines.append("")
    return "\n".join(lines)


def render_direct() -> str:
    """生成必须直连的规则。

    控制面走代理会导致节点掉线或登录异常；Tailscale 内网地址段和
    STUN、打洞端口被代理接管会导致设备间通信中断。
    """
    lines = [
        "# 必须直连的规则。顺序上应放在官方 DERP 规则之前。",
        "",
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
    return "\n".join(lines)


def build_outputs(policy: str) -> dict[str, str]:
    """生成全部规则文件内容。"""
    derpmap = fetch_derpmap(DERPMAP_URL)
    hosts, ipv4, ipv6, region_count = collect_nodes(derpmap)
    if not hosts:
        raise SystemExit("未解析到任何官方 DERP 节点，DERP map 结构可能已变化")

    return {
        "tailscale-direct.list": render_direct(),
        "tailscale-derp-hosts.list": render_derp_hosts(hosts, policy, region_count),
        "tailscale-derp-ips.list": render_derp_ips(ipv4, ipv6, policy),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--policy",
        default="HK",
        help="官方 DERP 使用的 Loon 策略名，默认 HK",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="只校验生成结果是否与仓库内文件一致，不写入",
    )
    args = parser.parse_args()

    try:
        outputs = build_outputs(args.policy)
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

    if args.check and stale:
        print("规则文件与官方 DERP map 不一致，请运行生成脚本。", file=sys.stderr)
        return 1
    if args.check:
        print("规则文件与官方 DERP map 一致。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
