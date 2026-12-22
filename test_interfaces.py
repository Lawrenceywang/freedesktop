"""Synthetic Linux interface and route snapshots. No networking or host probes."""

from ipaddress import ip_address
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from desktop import interfaces


def order(devices, routes, addresses=None):
    by_ip = {ip_address(ip): [info] for ip, info in devices.items()}
    with (
        patch.object(interfaces, "_interfaces", return_value=by_ip),
        patch.object(interfaces, "_defaults", return_value=routes),
    ):
        return interfaces.order_addresses(
            list(devices) if addresses is None else addresses
        )


class TestInterfaces(unittest.TestCase):
    def test_dual_stack_multihoming_and_vpn(self):
        devices = {
            "10.8.0.2": ("tun0", False),
            "192.168.1.10": ("wlan0", True),
            "fd23::7": ("wg0", False),
            "2001:db8:2::1": ("wlan0", True),
            "100.64.0.20": ("tailscale0", False),
            "10.0.0.4": ("eth0", True),
            "2001:db8:1::1": ("eth0", True),
        }
        routes = {
            (family, name): metric
            for family in (4, 6)
            for name, metric in (("eth0", 100), ("wlan0", 600))
        }
        self.assertEqual(
            order(devices, routes),
            [
                "2001:db8:1::1",
                "10.0.0.4",
                "2001:db8:2::1",
                "192.168.1.10",
                "10.8.0.2",
                "100.64.0.20",
                "fd23::7",
            ],
        )

    def test_default_before_unrouted_and_no_fake_address(self):
        devices = {
            "10.9.2.1": ("Meta", False),
            "198.19.12.1": ("tun0", False),
            "198.18.0.1": ("other", False),
            "10.88.0.1": ("clash-tun", False),
            "172.17.0.1": ("docker0", False),
            "172.19.0.1": ("br-ffffff987654", False),
            "2001:db8::12": ("eth1", True),
            "10.0.0.5": ("eth0", True),
        }
        routes = {(4, "eth0"): 200, (4, "Meta"): 1, (4, "docker0"): 1}
        self.assertEqual(order(devices, routes), ["10.0.0.5", "2001:db8::12"])

    def test_only_path(self):
        self.assertEqual(order({"198.18.0.1": ("Meta", False)}, {}), ["198.18.0.1"])
        self.assertEqual(order({"10.1.2.3": ("mihomo", False)}, {}), ["10.1.2.3"])
        self.assertEqual(order({"172.17.0.1": ("docker0", False)}, {}), [])
        self.assertEqual(
            order({"10.3.0.1": ("docker0", False)}, {(4, "docker0"): 1}), ["10.3.0.1"]
        )

    def test_normalize_filter_and_loopback(self):
        addresses = [
            "127.0.0.1",
            "::1",
            "::",
            "0.0.0.0",
            "0.0.0.1",
            "bad",
            "fe80::1",
            "169.254.0.2",
            "ff02::1",
            "224.0.0.1",
            "255.255.255.255",
            "fe80::1%3",
            "::ffff:192.0.2.1",
            "192.0.2.1",
            "2001:0db8::5",
            "2001:db8::5",
            "192.0.2.1",
        ]
        self.assertEqual(order({}, {}, addresses), ["2001:0db8::5", "192.0.2.1"])
        with patch.object(interfaces, "_interfaces", side_effect=AssertionError):
            self.assertEqual(
                interfaces.order_addresses(["127.0.0.1"] * 2), ["127.0.0.1"]
            )
            self.assertEqual(interfaces.order_addresses(["::1"]), ["::1"])
            self.assertEqual(interfaces.order_addresses([]), [])

    def test_route_parser(self):
        v4 = """Iface Destination Gateway Flags RefCnt Use Metric Mask
wlan0 00000000 0101A8C0 0003 0 0 600 00000000
eth0 00000000 0100000A 0003 0 0 100 00000000
eth0 00000000 0100000A 0003 0 0 900 00000000
tun0 00000000 0100000A 0003 0 0 1 00000080
bad 00000000
"""
        zero = "0" * 32
        v6 = f"""{zero} 00 {zero} 00 {zero} 00000400 0 0 00000003 eth1
{zero} 00 {zero} 00 {zero} ffffffff 0 0 00200201 lo
{zero} 40 {zero} 00 {zero} 00000001 0 0 00000003 eth2
"""
        with patch.object(interfaces, "_read", side_effect=[v4, v6]):
            self.assertEqual(
                interfaces._defaults(),
                {(4, "wlan0"): 600, (4, "eth0"): 100, (6, "eth1"): 1024},
            )

    def test_adapter_tuple_alias_and_inactive(self):
        def adapter(name, address):
            return SimpleNamespace(name=name, ips=[SimpleNamespace(ip=address)])

        fake = SimpleNamespace(
            get_adapters=lambda: [
                adapter("eth0:1", "10.0.0.9"),
                adapter("eth1", ("2001:db8::1", 0, 0)),
                adapter("eth2", "192.168.1.42"),
            ]
        )
        with (
            patch.dict("sys.modules", {"ifaddr": fake}),
            patch.object(interfaces, "_read", side_effect=["up", "up", "down"]),
            patch.object(interfaces.Path, "is_dir", return_value=True),
            patch.object(interfaces, "_defaults", return_value={(4, "eth0"): 1}),
        ):
            self.assertEqual(
                interfaces.order_addresses(["192.168.1.42", "2001:db8::1", "10.0.0.9"]),
                ["10.0.0.9", "2001:db8::1"],
            )

    def test_missing_metadata(self):
        with (
            patch.dict("sys.modules", {"ifaddr": None}),
            patch.object(interfaces.Path, "read_text", side_effect=PermissionError),
        ):
            self.assertEqual(
                interfaces.order_addresses(["10.0.0.5", "2001:db8::1"]),
                ["2001:db8::1", "10.0.0.5"],
            )

    def test_inaccessible_sysfs(self):
        device = SimpleNamespace(name="eth0", ips=[SimpleNamespace(ip="10.1.0.3")])
        fake = SimpleNamespace(get_adapters=lambda: [device])
        with (
            patch.dict("sys.modules", {"ifaddr": fake}),
            patch.object(interfaces.Path, "read_text", side_effect=PermissionError),
            patch.object(interfaces.Path, "is_dir", side_effect=PermissionError),
        ):
            self.assertEqual(interfaces.order_addresses(["10.1.0.3"]), ["10.1.0.3"])


if __name__ == "__main__":
    unittest.main()
