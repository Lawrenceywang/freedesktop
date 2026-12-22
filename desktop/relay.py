"""Encrypted HTTPS fallback for the public controller after ICE fails."""

import asyncio
import base64
from collections import deque
import hashlib
from http.client import HTTPSConnection, RemoteDisconnected
import json
import queue
import re
import struct
import threading
import time
from urllib.parse import urlsplit
from urllib.request import Request, getproxies, proxy_bypass

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .relay_video import RelayScreen
from .session import BACKGROUND_TIMEOUT, Session
from .signaling import HttpClient, PIPE

FIRST_FRAME_WAIT = 35
BLOCK = 16 * 1024
FLUSH_BOUNDARY = 4 * BLOCK
MAX_PENDING = 6 * BLOCK


def endpoint(key):
    return PIPE + "fd3-" + hashlib.sha256(key).hexdigest()


def decode_batch(cipher, seq, data):
    if len(data) > 5600:
        raise ValueError("Control packet too large")
    plain = cipher.decrypt(
        seq.to_bytes(12, "big"), base64.b64decode(data, validate=True), b"fd3/control"
    )
    if len(plain) > 4096:
        raise ValueError("Control batch too large")
    events = json.loads(plain)
    if (
        not isinstance(events, list)
        or not 1 <= len(events) <= 32
        or not all(
            isinstance(event, list) and event and isinstance(event[0], str)
            for event in events
        )
    ):
        raise ValueError("Invalid control batch")
    return events


def video_packet(cipher, seq, frame, events, applied=None):
    width, height, x, y, image = frame
    metadata = [width, height, x, y, events]
    if applied is not None:
        metadata.append(applied)
    header = json.dumps(metadata, separators=(",", ":")).encode()
    # End each large record on a buffer boundary. Otherwise the tail
    # of a JPEG can be held by a proxy while both peers wait for its ACK.
    size = len(header) + len(image) + 22  # 4-byte length, 2-byte header size, GCM tag
    if applied is not None or size >= BLOCK or events or not image or seq == 0:
        header += b" " * (-size % BLOCK)
    if len(header) > 65535:
        raise ValueError("Too many pending events")
    data = struct.pack(">H", len(header)) + header + image
    payload = cipher.encrypt(seq.to_bytes(12, "big"), data, b"fd3/video")
    return struct.pack(">I", len(payload)) + payload


def control_connection():
    """Use the same configured HTTPS route for all reads on this lane."""
    proxy = getproxies().get("https")
    if not proxy or proxy_bypass("ppng.io"):
        return HTTPSConnection("ppng.io", timeout=18)
    route = urlsplit(proxy)
    if route.scheme != "http" or route.username is not None or not route.hostname:
        return None  # urllib handles authenticated and non-HTTP proxies.
    conn = HTTPSConnection(route.hostname, route.port or 80, timeout=18)
    conn.set_tunnel("ppng.io", 443)
    return conn


def get_batch(client, url, seq, cipher):
    req = Request(f"{url}-{seq}", headers={"Cache-Control": "no-store"})
    # A poll can start just before Android suspends the page. The session
    # watchdog closes all polls sooner on a stalled foreground connection.
    timeout = 18 if seq == 0 else BACKGROUND_TIMEOUT + 5
    # Reuse one TLS connection per reader. On long routes a TCP and TLS
    # handshake per tap would delay every command behind the first two.
    if url.startswith("https://ppng.io/"):
        for attempt in range(2):
            if client.closed:
                raise ConnectionAbortedError()
            reuse = client.connection is not None
            if not reuse:
                client.connection = control_connection()
                if client.connection is None:
                    break
            conn = client.connection
            try:
                conn.request("GET", urlsplit(req.full_url).path, headers=req.headers)
                # Pause or a failed stream may have closed the client while
                # TLS was still connecting and there was no socket to stop.
                if client.closed:
                    conn.close()
                    raise ConnectionAbortedError()
                if conn.sock is not None:
                    conn.sock.settimeout(timeout)
                with conn.getresponse() as response:
                    if response.status != 200:
                        raise ConnectionError("Relay control unavailable")
                    return decode_batch(cipher, seq, response.read(5601))
            except (RemoteDisconnected, BrokenPipeError, ConnectionResetError):
                conn.close()
                client.connection = None
                if not reuse or attempt:
                    raise
    with client.http.open(req, timeout=timeout) as response:
        return decode_batch(cipher, seq, response.read(5601))


def stream_video(client, url, outgoing, stop):
    def chunks():
        while not stop.is_set():
            try:
                yield outgoing.get(timeout=0.2)
            except queue.Empty:
                continue

    request = Request(
        url,
        data=chunks(),
        headers={
            "Content-Type": "application/octet-stream",
            "Cache-Control": "no-store",
        },
    )
    with client.http.open(request, timeout=15) as response:
        response.read(4096)
    if not stop.is_set():
        raise ConnectionError("Relay closed")


async def run_relay(device, secret, *, viewer, connected, revoke, confirm_ticket):
    """Only the owner of both fresh keys can start and control this session."""
    control, video = secret[:32], secret[32:]
    c_url, v_url = endpoint(control), endpoint(video)
    c_key, v_key = AESGCM(control), AESGCM(video)
    # Only the Linux side needs streaming upload. Mobile browsers submit
    # ordinary bounded POSTs; pre-open the next GET to overlap their RTT.
    inputs = [HttpClient(), HttpClient()]
    output = HttpClient()
    stop = threading.Event()
    outgoing = queue.Queue(maxsize=2)
    screen = session = None
    tasks = []
    try:
        hello = await asyncio.to_thread(get_batch, inputs[0], c_url, 0, c_key)
        if hello != [["hello", 1]]:
            raise ValueError("Invalid relay handshake")
        screen = RelayScreen()
        await screen.prepare()
        session = Session(device, screen)
        marker = re.search(r"^a=x-fd-viewer:([0-9a-f]{16})\r?$", viewer, re.M)
        if marker:
            session.follow_viewer(f"[FD-{marker[1]}]")
        events = []
        if screen.monitors:
            events.append(screen.display_info())
        screen.on("display", lambda: events.append(screen.display_info()))
        sent = applied = 0
        ack = -1
        acknowledged_at = time.monotonic()
        pending = deque()
        received = asyncio.Event()
        # Start conservatively. A backlog of JPEG updates delays every pong
        # behind it on the same ordered stream.
        window = 2 * BLOCK

        async def controls():
            nonlocal ack, acknowledged_at, applied, window
            seq = 1
            ticket_frame = None
            reads = deque()

            def start(n):
                return asyncio.create_task(
                    asyncio.to_thread(get_batch, inputs[n % 2], c_url, n, c_key)
                )

            try:
                reads.extend((start(1), start(2)))
                while True:
                    batch = await reads[0]
                    reads.popleft()
                    reads.append(start(seq + 2))
                    seq += 1
                    for event in batch:
                        if event[0] == "bye":
                            revoke()
                            return
                        if event[0] == "ack":
                            if (
                                len(event) != 2
                                or type(event[1]) is not int
                                or not max(0, ack) <= event[1] < sent
                            ):
                                raise ValueError("Invalid video acknowledgment")
                            if ack < 0:
                                session.connected = True
                                events.append(["resume", connected()])
                                ticket_frame = sent
                            if event[1] > ack:
                                ack = event[1]
                                if ticket_frame is not None and ack >= ticket_frame:
                                    confirm_ticket()
                                    ticket_frame = None
                                session.last = acknowledged_at = time.monotonic()
                                while pending and pending[0][0] <= ack:
                                    _, _, queued_at = pending.popleft()
                                age = acknowledged_at - queued_at
                                if age > 1.25:
                                    window = BLOCK
                                elif age < 0.7:
                                    window = min(MAX_PENDING, window + BLOCK)
                            continue
                        if ack < 0:
                            raise ValueError("No decoded frame acknowledged")
                        response = session.consume(
                            json.dumps(event, ensure_ascii=False)
                        )
                        if response:
                            events.append(json.loads(response))
                        if len(events) > 128:
                            raise ValueError("Relay backpressure")
                    applied = seq - 1
                    received.set()
            finally:
                for task in reads:
                    task.cancel()
                await asyncio.gather(*reads, return_exceptions=True)

        async def frames():
            nonlocal sent
            last = 0
            offset = 0
            dimensions = None
            while True:
                now = time.monotonic()
                if ack < 0:
                    if now - acknowledged_at > FIRST_FRAME_WAIT:
                        raise TimeoutError("未收到首帧确认")
                elif not session.watchdog(now) or now - acknowledged_at > (
                    BACKGROUND_TIMEOUT if session.hidden else 20
                ):
                    raise TimeoutError("中继确认超时")

                if outgoing.full():
                    await asyncio.sleep(0.02)
                    continue

                # Keep the ticket separate. Coalesce subsequent pongs with
                # screen updates so continuous pings cannot starve the video.
                window_full = (
                    len(pending) >= 4 or sum(size for _, size, _ in pending) >= window
                )
                # Some paths only release complete 32/64 KiB blocks. If an
                # ACK stalls, finish this block with empty encrypted records.
                # At most three extra records, even if no reply ever arrives.
                flush = (
                    offset
                    and pending
                    and now - max(acknowledged_at, pending[0][2]) >= 1.5
                )
                ticket = events and events[0][0] == "resume"
                # Only one standalone control reply may be waiting behind
                # the picture. Let later pings share the next available slot.
                reply = events and window_full and len(pending) < 4 and pending[-1][1]
                if dimensions and (flush or ticket or reply):
                    frame = (*dimensions, 0, 0, b"")
                elif (sent and ack < 0) or window_full:
                    received.clear()
                    try:
                        await asyncio.wait_for(received.wait(), 0.25)
                    except asyncio.TimeoutError:
                        pass
                    continue
                else:
                    frame = await screen.recv()
                    if not frame[-1] and not events and now - last < 1:
                        continue
                    dimensions = frame[:2]

                packet = video_packet(v_key, sent, frame, events, applied)
                events.clear()
                outgoing.put_nowait(packet)
                offset = (offset + len(packet)) % FLUSH_BOUNDARY
                pending.append(
                    (sent, len(packet) if frame[-1] else 0, time.monotonic())
                )
                sent += 1
                last = now

        tasks = [
            asyncio.create_task(job)
            for job in (
                asyncio.to_thread(stream_video, output, v_url, outgoing, stop),
                controls(),
                frames(),
            )
        ]
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            task.result()
    finally:
        stop.set()
        for task in tasks:
            task.cancel()
        for client in (*inputs, output):
            client.close()
        try:
            if session is not None:
                session.stop()
        finally:
            await asyncio.gather(*tasks, return_exceptions=True)
            if screen is not None:
                await screen.aclose()
