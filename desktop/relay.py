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
from .session import Session
from .signaling import HttpClient, PIPE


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
    # Small responses (especially the reconnect ticket and pongs) can sit
    # behind an HTTP intermediary's read buffer indefinitely on an idle
    # desktop. JSON whitespace keeps older clients compatible. Include the
    # length prefix, metadata size and GCM tag in the 16 KiB wire budget.
    if events or not image or seq == 0:
        header = header.ljust(max(0, 16 * 1024 - len(image) - 22))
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
                with conn.getresponse() as response:
                    if response.status != 200:
                        raise ConnectionError("Relay control unavailable")
                    return decode_batch(cipher, seq, response.read(5601))
            except (RemoteDisconnected, BrokenPipeError, ConnectionResetError):
                conn.close()
                client.connection = None
                if not reuse or attempt:
                    raise
    with client.http.open(req, timeout=18) as response:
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


async def run_relay(device, secret, *, viewer, connected, revoke):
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

        async def controls():
            nonlocal ack, acknowledged_at, applied
            seq = 1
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
                            if event[1] > ack:
                                ack = event[1]
                                session.last = acknowledged_at = time.monotonic()
                                while pending and pending[0][0] <= ack:
                                    pending.popleft()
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
            finally:
                for task in reads:
                    task.cancel()
                await asyncio.gather(*reads, return_exceptions=True)

        async def frames():
            nonlocal sent
            last = 0
            while True:
                now = time.monotonic()
                if not session.watchdog(now) or now - acknowledged_at > 20:
                    raise TimeoutError("Relay timeout")
                # Never skip a delta rectangle. Pause capture before queueing
                # more updates than the browser can consume.
                if (
                    outgoing.full()
                    or len(pending) >= 10
                    or sum(size for _, size in pending) >= 768 * 1024
                ):
                    await asyncio.sleep(0.02)
                    continue
                frame = await screen.recv()
                if not frame[-1] and not events and now - last < 1:
                    continue
                packet = video_packet(v_key, sent, frame, events, applied)
                events.clear()
                outgoing.put_nowait(packet)
                pending.append((sent, len(packet)))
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
