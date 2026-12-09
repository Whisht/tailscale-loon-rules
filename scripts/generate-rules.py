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


def build_outputs() -> dict[str, str]:
    """生成全部规则文件内容。"""
    derpmap = fetch_derpmap(DERPMAP_URL)
    hosts, ipv4, ipv6, _ = collect_nodes(derpmap)
    if not hosts:
        raise SystemExit("未解析到任何官方 DERP 节点，DERP map 结构可能已变化")

    return {
        "tailscale-direct.list": render_direct(),
        "tailscale-derp-hosts.list": render_derp_hosts(hosts),
        "tailscale-derp-ips.list": render_derp_ips(ipv4, ipv6),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check",
        action="store_true",
        help="只校验生成结果是否与仓库内文件一致，不写入",
    )
    args = parser.parse_args()

    try:
        outputs = build_outputs()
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
