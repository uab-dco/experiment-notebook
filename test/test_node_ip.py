#!/usr/bin/env python3
"""Tests of how enb learns the address of a node, which must not depend on having internet access."""
import os
import socket
import unittest
from types import SimpleNamespace
from unittest import mock

from test_all import options

import enb
import enb._misc


def interfaces(**addresses):
    """Patches for psutil with the given interfaces (name -> IPv4 address), all up."""
    addrs = {name: [SimpleNamespace(family=socket.AF_INET, address=ip)] for name, ip in addresses.items()}
    stats = {name: SimpleNamespace(isup=True) for name in addresses}
    return (mock.patch("psutil.net_if_addrs", return_value=addrs),
            mock.patch("psutil.net_if_stats", return_value=stats))


class TestGetNodeIp(unittest.TestCase):
    def get(self, routes, **addresses):
        addrs, stats = interfaces(**addresses)
        header = "Iface\tDestination\tGateway\tFlags\tRefCnt\tUse\tMetric\tMask\n"
        with addrs, stats, mock.patch("builtins.open", mock.mock_open(read_data=header + routes)), \
                mock.patch("socket.socket", side_effect=AssertionError("no socket is needed")):
            return enb._misc.get_node_ip()

    def test_without_default_route(self):
        routes = "eth0\t0000630A\t00000000\t0001\t0\t0\t0\t00FFFFFF\n"
        self.assertEqual("10.99.0.1", self.get(routes, lo="127.0.0.1", eth0="10.99.0.1"))

    def test_the_interface_of_the_default_route_is_preferred(self):
        routes = "eth1\t00000000\t0100630A\t0003\t0\t0\t100\t00000000\n"
        self.assertEqual("10.99.1.1", self.get(routes, eth0="10.99.0.1", eth1="10.99.1.1"))

    def test_without_any_network(self):
        self.assertEqual("127.0.0.1", self.get("", lo="127.0.0.1"))
        self.assertEqual("127.0.0.1", self.get(""))


class TestIsRemoteNode(unittest.TestCase):
    def is_remote(self, head_ip, ray_ip):
        node = SimpleNamespace(node_ip_address=ray_ip)
        fake_ray = SimpleNamespace(_private=SimpleNamespace(worker=SimpleNamespace(_global_node=node)))
        ray_module = enb.parallel._ray
        with mock.patch.object(ray_module, "ray", fake_ray, create=True), \
                mock.patch.object(ray_module, "_ray_present", True), \
                mock.patch.object(ray_module, "is_parallel_process", return_value=True), \
                mock.patch.object(enb._misc, "get_node_ip", side_effect=AssertionError("ray knows the address")), \
                mock.patch.dict(os.environ, {"_head_node_ip": head_ip}):
            return ray_module.is_remote_node()

    def test_compares_the_address_that_ray_has(self):
        self.assertFalse(self.is_remote("10.99.0.1", "10.99.0.1"))
        self.assertTrue(self.is_remote("10.99.0.1", "10.99.0.2"))


if __name__ == "__main__":
    unittest.main()
