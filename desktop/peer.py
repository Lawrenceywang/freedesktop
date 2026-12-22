"""WebRTC transport and bounded lifetime for one viewer."""

import asyncio
import json
import time
import re

from aiortc import (
    RTCBundlePolicy,
    RTCConfiguration,
    RTCIceServer,
    RTCPeerConnection,
    RTCRtpSender,
    RTCSessionDescription,
)

from aiortc.exceptions import OperationError
from aiortc.sdp import parameters_from_sdp

from .ice import Gathering, PRIMARY, wait_for_peer_checks
from .session import Session
from .video import Screen

STUN = f"stun:{PRIMARY[0]}:{PRIMARY[1]}"


def new_peer(servers=(), *, stun=STUN):
    ice = [RTCIceServer(urls=stun)] if stun else []
    for entry in servers:
        ice.append(
            RTCIceServer(
                urls=entry["urls"],
                username=entry["username"],
                credential=entry["credential"],
            )
        )
    # Chrome puts candidates on the first BUNDLE media section only. With
    # MAX_BUNDLE aiortc 1.15 overwrites them with the empty SCTP section.
    # BALANCED lets setRemoteDescription merge onto the video transport.
    return RTCPeerConnection(
        RTCConfiguration(iceServers=ice, bundlePolicy=RTCBundlePolicy.BALANCED)
    )


def receiver_level(offer, answer):
    """Read the remote limit for the selected H.264 payload (RFC 6184)."""
    media = next(line for line in answer.splitlines() if line.startswith("m=video "))
    payload = media.split()[3]
    prefix = f"a=fmtp:{payload} "
    fmtp = next(
        (line[len(prefix) :] for line in offer.splitlines() if line.startswith(prefix)),
        "",
    )
    params = parameters_from_sdp(fmtp)
    if str(params.get("level-asymmetry-allowed")) != "1":
        return 31
    declared = str(params.get("profile-level-id", "42e01f"))[-2:]
    extra = str(params.get("max-recv-level", "001f"))[-2:]
    limit = max(int(declared, 16), int(extra, 16))
    return max(level for level in (31, 32, 40, 42, 50) if level <= limit)


async def answer(
    pc,
    sdp,
    screen,
    session,
    ended,
    *,
    direct=False,
    connected=None,
    channels=None,
    revoke=None,
    public=False,
):
    if direct and re.search(r"\btyp\s+relay\b", sdp, re.I):
        raise ValueError("仅直连模式不接受中继")
    # WAN peers cannot resolve each other's .local addresses. An incoming
    # connectivity check can still yield a usable peer-reflexive candidate.
    lines = [line for line in sdp.splitlines() if line.startswith("a=candidate:")]
    if lines and all(".local " in line for line in lines):
        sdp = sdp.replace("a=end-of-candidates\r\n", "")

    await screen.prepare()
    marker = re.search(r"^a=x-fd-viewer:([0-9a-f]{16})\r?$", sdp, re.M)
    if marker:
        session.follow_viewer(f"[FD-{marker[1]}]")

    @screen.on("display")
    def report_displays():
        channel = channels.get("controls")
        if (
            not ended.is_set()
            and channel
            and channel.readyState == "open"
            and screen.monitors
        ):
            channel.send(json.dumps(screen.display_info()))

    @pc.on("connectionstatechange")
    def state():
        if pc.connectionState in ("failed", "closed"):
            ended.set()

    if channels is None:
        channels = {}

    @pc.on("datachannel")
    def on_channel(channel):
        label = channel.label
        if ended.is_set() or label not in ("controls", "motion") or label in channels:
            channel.close()
            return
        channels[label] = channel
        if label == "controls":
            session.connected = True
            session.last = session.last_control = time.monotonic()
            if connected:
                ticket = connected()
                if ticket:
                    channel.send(json.dumps(["resume", ticket]))
            report_displays()
            channel.on("close", ended.set)

        @channel.on("message")
        def receive(msg):
            if ended.is_set() or not session.connected:
                return
            if label == "controls" and msg == '["bye"]':
                if revoke:
                    revoke()
                ended.set()
                return
            response = session.consume(msg, motion=label == "motion")
            if (
                response
                and channel.readyState == "open"
                and channel.bufferedAmount < 8192
            ):
                channel.send(response)

    tx = pc.addTransceiver(screen, direction="sendonly")
    tx.setCodecPreferences(
        [
            c
            for c in RTCRtpSender.getCapabilities("video").codecs
            if c.mimeType.lower() in ("video/h264", "video/rtx")
        ]
    )
    await pc.setRemoteDescription(RTCSessionDescription(sdp=sdp, type="offer"))
    gathering = Gathering(retry="a=x-fd-retry:2" in sdp.splitlines())
    gatherer = tx.sender.transport.transport.iceGatherer
    wait_for_peer_checks(gatherer._connection)
    with gathering.install(gatherer, public=public):
        await pc.setLocalDescription(await pc.createAnswer())
    description = pc.localDescription.sdp
    screen.max_level = receiver_level(sdp, description)
    if public:
        description += f"a=x-fd-map:{gathering.mapping}\r\n"
    return description


def tcp_servers(servers):
    """aiortc gathers one TURN endpoint. Retry TCP only if UDP yielded no relay."""
    for entry in servers:
        urls = entry["urls"]
        if isinstance(urls, str):
            urls = [urls]
        for url in urls[1:]:
            if "transport=tcp" in url or url.startswith("turns:"):
                return [{**entry, "urls": url}]
    return []


async def share(
    device,
    sdp,
    servers,
    reply,
    *,
    direct=False,
    source=Screen,
    connect_timeout=18,
    connected=None,
    revoke=None,
    public=False,
):
    routes = [()] if direct else [servers]
    tcp = tcp_servers(servers) if not direct else []
    if tcp:
        routes.append(tcp)
    for index, route in enumerate(routes):
        pc = new_peer(route)
        ended = asyncio.Event()
        screen = source()
        session = Session(device, screen)
        channels = {}
        screen.on("ended", ended.set)
        try:
            negotiation = answer(
                pc,
                sdp,
                screen,
                session,
                ended,
                direct=direct,
                connected=connected,
                channels=channels,
                revoke=revoke,
                public=public,
            )
            try:
                result = await asyncio.wait_for(negotiation, 11)
            except (asyncio.TimeoutError, OperationError):
                # No answer has been sent yet. Let this client retry without
                # terminating the desktop worker or retrying a live session.
                if index + 1 < len(routes):
                    continue
                await reply(None)
                return False
            if (
                index + 1 < len(routes)
                and " typ relay " not in result
                and " typ srflx " not in result
            ):
                continue
            await reply(result)
            session.last = session.last_control = time.monotonic()
            deadline = session.last + connect_timeout
            last_solicit = 0
            while not ended.is_set():
                now = time.monotonic()
                if not session.connected and now >= deadline:
                    break
                if not session.watchdog(now):
                    break
                # Browser timer throttling must not be the only heartbeat clock.
                if (
                    session.connected
                    and now - session.last_control >= 2
                    and now - last_solicit >= 2
                ):
                    channel = channels.get("motion") or channels["controls"]
                    if channel.readyState == "open" and channel.bufferedAmount < 1024:
                        channel.send('["beat"]')
                        last_solicit = now
                try:
                    await asyncio.wait_for(ended.wait(), 0.5)
                except asyncio.TimeoutError:
                    pass
            return session.connected
        finally:
            ended.set()
            try:
                session.stop()
            finally:
                try:
                    # Stop the RTP sender before shutting down its capture thread.
                    await pc.close()
                finally:
                    await screen.aclose()
