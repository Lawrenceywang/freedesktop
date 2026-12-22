"""Rank only the local addresses already supplied by aioice, without probing."""

from ipaddress import ip_address, ip_network
from itertools import zip_longest
from pathlib import Path
import re


_FAKE = ip_network("198.18.0.0/15")
_ULA = ip_network("fc00::/7")
_CONTAINER = re.compile(r"docker\d*|br-[0-9a-f]{12}|veth[0-9a-f]+|podman\d+|cni\d+")
_PROXY = re.compile(r"(?:clash|flclash|mihomo|meta|sing-box)(?:[-_]?tun)?[-_]?\d*")


def _read(path):
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _defaults():
    """Best active default metric by IP family and device. No route changes."""
    routes = {}
    for version, filename in ((4, "route"), (6, "ipv6_route")):
        for line in _read(Path("/proc/net") / filename).splitlines():
            fields = line.split()
            try:
                if version == 4:
                    if fields[1] != "00000000" or fields[7] != "00000000":
                        continue
                    name, flags, metric = fields[0], int(fields[3], 16), int(fields[6])
                else:
                    if fields[0] != "0" * 32 or fields[1] != "00":
                        continue
                    name, flags, metric = (
                        fields[9],
                        int(fields[8], 16),
                        int(fields[5], 16),
                    )
            except (IndexError, ValueError):
                continue
            if flags & 1 and not flags & 0x200:  # RTF_UP, not RTF_REJECT
                key = (version, name)
                routes[key] = min(metric, routes.get(key, metric))
    return routes


def _interfaces():
    """Map address aliases to device names, ignoring unavailable metadata."""
    try:
        import ifaddr

        adapters = ifaddr.get_adapters()
    except (ImportError, OSError, ValueError):
        return {}
    result = {}
    for adapter in adapters:
        name = adapter.name.split(":", 1)[0]
        path = Path("/sys/class/net") / name
        down = _read(path / "operstate").strip() in {
            "down",
            "lowerlayerdown",
            "notpresent",
        }
        try:
            physical = (path / "device").is_dir()
        except OSError:
            physical = False
        for entry in adapter.ips:
            try:
                ip = ip_address(
                    entry.ip[0] if isinstance(entry.ip, tuple) else entry.ip
                )
            except ValueError:
                continue
            devices = result.setdefault(ip, [])
            if not down:
                devices.append((name, physical))
    return result


def order_addresses(addresses: list[str]) -> list[str]:
    """Prefer routed uplinks and alternate address families within each tier."""
    unique = {}
    for value in addresses:
        if not isinstance(value, str) or "%" in value:
            continue
        try:
            ip = ip_address(value)
        except ValueError:
            continue
        if not ip.is_loopback and (
            ip.is_unspecified
            or ip.is_multicast
            or ip.is_link_local
            or ip.is_reserved
            or (ip.version == 4 and ip.packed[0] == 0)
        ):
            continue
        unique.setdefault(ip, value)
    if all(ip.is_loopback for ip in unique):
        return list(unique.values())  # Includes the isolated loopback test setup.

    devices, routes = _interfaces(), _defaults()
    groups = {}
    for ip, value in unique.items():
        if ip.is_loopback:
            continue
        ranks = []
        for name, physical in devices.get(ip, [("", False)]):
            metric = routes.get((ip.version, name))
            label = name.lower()
            # A generic tun0 may be a legitimate VPN. Avoid classifying it by
            # name alone. Keep proxy-only configurations as a last resort.
            if _CONTAINER.fullmatch(label):
                if metric is None:
                    continue
                fallback = 3
            elif ip in _FAKE:
                fallback = 2
            else:
                fallback = int(bool(_PROXY.fullmatch(label)))
            tier = 2 * (metric is None) + int(not physical)
            ranks.append((fallback, tier, ip in _ULA, metric or 0))
        if ranks:
            fallback, tier, ula, metric = min(ranks)
            families = groups.setdefault((fallback, tier, ula), {4: [], 6: []})
            families[ip.version].append((metric, value))

    if not groups:
        return []
    preferred = min(groups)[0]
    ordered = []
    for group in sorted(groups):
        if group[0] != preferred:
            break
        v6, v4 = (
            sorted(groups[group][family], key=lambda item: item[0]) for family in (6, 4)
        )
        for pair in zip_longest(v6, v4):
            ordered.extend(item[1] for item in pair if item)
    return ordered
