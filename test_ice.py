"""Exercise the packaged ICE transport against two in-process STUN endpoints."""

import asyncio
import socket
import unittest
from unittest.mock import AsyncMock, Mock, patch

from aioice import Connection, stun
from aioice.ice import CandidatePair
from aiortc.exceptions import OperationError

from desktop.ice import Gathering, PRIMARY, wait_for_peer_checks
from desktop.peer import new_peer, share
from desktop.video import Screen


class Reflector(asyncio.DatagramProtocol):
    def __init__(self, address):
        self.address = address
        self.sources = set()

    def connection_made(self, transport):
        self.transport = transport

    def datagram_received(self, data, addr):
        self.sources.add(addr[:2])
        if self.address:
            request = stun.parse_message(data)
            result = stun.Message(
                stun.Method.BINDING,
                stun.Class.RESPONSE,
                request.transaction_id,
                {"XOR-MAPPED-ADDRESS": self.address},
            )
            self.transport.sendto(bytes(result), addr)


class TestIce(unittest.IsolatedAsyncioTestCase):
    async def test_late_triggered_pair_can_still_win(self):
        conn = Connection(ice_controlling=False)
        wait_for_peer_checks(conn)
        try:
            with patch("aioice.ice.get_host_addresses", return_value=["127.0.0.1"]):
                await conn.gather_candidates()
            path = conn._protocols[0]
            outbound = CandidatePair(path, path.local_candidate)
            conn._check_list.append(outbound)
            outbound.state = CandidatePair.State.FAILED
            conn.check_complete(outbound)
            self.assertFalse(conn._check_list_done)
            self.assertFalse(conn._nominated)
            incoming = CandidatePair(path, path.local_candidate)
            conn._check_list.append(incoming)
            incoming.state = CandidatePair.State.SUCCEEDED
            incoming.nominated = True
            conn.check_complete(incoming)
            self.assertTrue(conn._check_list_done)
            self.assertIs(conn._nominated[1], incoming)
        finally:
            await conn.close()
        self.assertFalse(conn.check_periodic())

    async def collect(self, ip, responses):
        loop = asyncio.get_running_loop()
        plan = Gathering()
        plan.timeout = 0.35
        reflectors = []
        for value in responses:
            transport, server = await loop.create_datagram_endpoint(
                lambda: Reflector(value), local_addr=(ip, 0)
            )
            self.addCleanup(transport.close)
            reflectors.append(server)
        plan.servers = [s.transport.get_extra_info("sockname")[:2] for s in reflectors]
        peer = new_peer()
        self.addAsyncCleanup(peer.close)
        peer.createDataChannel("controls")
        gatherer = peer.sctp.transport.transport.iceGatherer
        with (
            patch("aioice.ice.get_host_addresses", return_value=[ip]),
            plan.install(gatherer, public=True),
        ):
            await peer.setLocalDescription(await peer.createOffer())
        self.assertEqual(gatherer._connection.stun_server, PRIMARY)
        self.assertNotIn("get_component_candidates", vars(gatherer._connection))
        host, *mapped = gatherer.getLocalCandidates()
        for server in reflectors:
            self.assertEqual(server.sources, {(ip, host.port)})
        for candidate in mapped:
            self.assertEqual(candidate.type, "srflx")
            self.assertEqual(candidate.relatedPort, host.port)
            self.assertEqual(candidate.relatedAddress, ip)
        return plan.mapping, [(c.ip, c.port) for c in mapped]

    async def test_mapping_depends_on_destination(self):
        values = [("203.0.113.1", 41111), ("203.0.113.1", 42222)]
        self.assertEqual(await self.collect("127.0.0.1", values), ("varied", values))

    async def test_deduplicate_and_handle_unresponsive_server(self):
        value = ("203.0.113.1", 41111)
        for first, kind in ((value, "stable"), (None, "unknown")):
            self.assertEqual(
                await self.collect("127.0.0.1", [first, value]), (kind, [value])
            )

    async def test_ipv6_mapping(self):
        try:
            with socket.socket(socket.AF_INET6, socket.SOCK_DGRAM) as sock:
                sock.bind(("::1", 0))
        except OSError:
            self.skipTest("IPv6 loopback unavailable")
        value = ("2001:db8::1", 45678)
        self.assertEqual(await self.collect("::1", [value, value]), ("stable", [value]))

    async def test_initial_negotiation_failure_releases_worker(self):
        for error in (asyncio.TimeoutError(), OperationError("unsupported codec")):
            reply = AsyncMock()
            screen = Screen()
            with patch("desktop.peer.answer", side_effect=error):
                used = await share(Mock(), "", [], reply, source=lambda: screen)
            self.assertFalse(used)
            reply.assert_awaited_once_with(None)
            self.assertEqual(screen.readyState, "ended")
