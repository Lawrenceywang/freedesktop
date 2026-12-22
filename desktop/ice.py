"""Dual-stack ICE gathering on the sockets used for connectivity checks."""

import asyncio
from contextlib import contextmanager
from ipaddress import ip_address
import socket

from aioice import Candidate, stun
from aioice.candidate import candidate_foundation, candidate_priority

from .interfaces import order_addresses

PRIMARY = ("stun.cloudflare.com", 3478)
SECONDARY = ("stun.l.google.com", 19302)


def wait_for_peer_checks(connection):
    # A response from a different port correctly fails its original pair.
    # On the answering side the browser may not even have our SDP yet.
    # Keep the checklist open for authenticated peer-reflexive checks until
    # share() closes this transport at its per-attempt deadline (ICE PAC).
    complete = connection.check_complete
    periodic = connection.check_periodic

    def check_complete(pair):
        if (
            pair.state == pair.State.FAILED
            and not connection.ice_controlling
            and not connection._check_list_done
        ):
            pair.task = None  # allow a subsequent triggered check
            return
        complete(pair)

    def check_periodic():
        # aioice can otherwise keep polling an empty mDNS checklist on close.
        return not connection._closed and (periodic() or not connection._check_list)

    connection.check_complete = check_complete
    connection.check_periodic = check_periodic


async def _binding(protocol, server):
    """Use the ICE socket itself. A separate probe gets a different mapping."""
    base = protocol.local_candidate
    version = ip_address(base.host).version
    family = socket.AF_INET if version == 4 else socket.AF_INET6
    results = await asyncio.get_running_loop().getaddrinfo(
        *server, family=family, type=socket.SOCK_DGRAM
    )
    target = results[0][4][:2]
    request = stun.Message(stun.Method.BINDING, stun.Class.REQUEST)
    response, source = await protocol.request(request, target)
    address, port = response.attributes["XOR-MAPPED-ADDRESS"]
    ip = ip_address(address)
    if (
        source != target
        or ip.version != version
        or ip.is_unspecified
        or ip.is_multicast
        or ip.is_link_local
        or ip.is_loopback
        or not 0 < port <= 65535
    ):
        return None
    return target, (address, port)


async def _mappings(protocol, servers, timeout):
    tasks = [asyncio.create_task(_binding(protocol, server)) for server in servers]
    try:
        await asyncio.wait(tasks, timeout=timeout)
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
        results = await asyncio.gather(*tasks, return_exceptions=True)
    # Different hostnames can resolve to the same server. Only compare
    # distinct destinations observed from this one base address and port.
    return dict(item for item in results if isinstance(item, tuple))


def _reflexive(base, target, mapped, preference):
    return Candidate(
        foundation=candidate_foundation("srflx", "udp", f"{base.host}/{target[0]}"),
        component=base.component,
        transport="udp",
        priority=candidate_priority(base.component, "srflx", preference),
        host=mapped[0],
        port=mapped[1],
        type="srflx",
        related_address=base.host,
        related_port=base.port,
    )


class Gathering:
    def __init__(self, retry=False):
        self.mapping = "unknown"
        self.servers = (SECONDARY, PRIMARY) if retry else (PRIMARY, SECONDARY)
        self.timeout = 4.0 if retry else 2.5

    async def extend(self, candidates, protocols):
        results = await asyncio.gather(
            *(_mappings(p, self.servers, self.timeout) for p in protocols)
        )
        seen = {(c.host, c.port) for c in candidates}
        for rank, (protocol, observations) in enumerate(zip(protocols, results)):
            base = protocol.local_candidate
            if len(observations) >= 2:
                if len(set(observations.values())) > 1:
                    self.mapping = "varied"
                elif self.mapping == "unknown":
                    self.mapping = "stable"
            for index, (target, mapped) in enumerate(observations.items()):
                if mapped in seen:
                    continue
                seen.add(mapped)
                pref = 65535 - rank * len(self.servers) - index
                candidates.append(_reflexive(base, target, mapped, pref))

    @contextmanager
    def install(self, gatherer, *, public):
        # aiortc 1.15 accepts only one STUN host. Keep aioice's socket
        # ownership, TURN handling and ICE checks. Limit this adapter to
        # the current transport during setLocalDescription.
        connection = gatherer._connection
        original = connection.get_component_candidates
        server = connection.stun_server
        multiple = public and server == PRIMARY and not connection.turn_server

        async def gather(component, addresses, timeout=5):
            ordered = order_addresses(addresses)
            candidates = await original(component, ordered, timeout)
            protocols = [
                p
                for p in connection._protocols
                if p.local_candidate.component == component
                and p.local_candidate.type == "host"
            ]
            for rank, protocol in enumerate(protocols):
                protocol.local_candidate.priority = candidate_priority(
                    component, "host", 65535 - rank
                )
            if multiple:
                await self.extend(candidates, protocols)
            return candidates

        try:
            if multiple:
                connection.stun_server = None
            connection.get_component_candidates = gather
            yield
        finally:
            del connection.get_component_candidates
            connection.stun_server = server
