"""Loopback-only mobile test of the public signaling and encrypted relay paths.

The default case drops both WebRTC answers. Use --direct-failed to repeat it
with a direct-only host, or --retry-success to accept the second answer.
Pass --no-ice or --no-h264 to
simulate missing capabilities, --buffered to hold small downstream updates
for 16 KiB, --relay-only to test an explicit ?relay=1 connection,
--slow-control to delay hello and suppress the first control POST receipt,
--large-first for a noisy initial desktop behind a block-buffering proxy,
or --reconnect to interrupt streams before and after ticket delivery.
"""

import argparse
import asyncio
from collections import defaultdict
from io import BytesIO
from pathlib import Path
from random import Random
from unittest.mock import Mock, patch

from PIL import Image
from playwright.async_api import async_playwright, expect

import host
from desktop.access import Profile
from desktop.envelope import room
from desktop.peer import new_peer
from desktop.relay import RelayScreen
from desktop.signaling import Settings
from test_browser import DualDisplay, expect_recovery


HEADERS = (
    b"HTTP/1.1 200 OK\r\nConnection: close\r\nCache-Control: no-store\r\n"
    b"Access-Control-Allow-Origin: *\r\nAccess-Control-Allow-Headers: Content-Type\r\n"
    b"Access-Control-Allow-Methods: GET, POST, OPTIONS\r\n"
)
BLOCK = 16 * 1024
FORCED = {"relay-only", "slow-control", "aborted", "large-first", "reconnect"}
RETRY = {"timeout", "direct-failed", "retry-success"}


def large_desktop():
    """Keep a blue center marker between two deterministic noisy side panels."""
    display = DualDisplay()
    frame = display.grab(display.monitors[2])
    w, h = frame.size
    noise = Image.frombytes("L", (w, h), Random(24).randbytes(w * h))
    # Size the fixture using the original full-resolution 4:4:4 settings,
    # independently of any future changes to the production encoder.
    for side in (608, 672, 544, 736, 480):
        image = Image.new("RGB", (w, h), (34, 136, 170))
        for x in (0, w - side):
            image.paste(noise.crop((x, 0, x + side, h)), (x, 0))
        encoded = BytesIO()
        image.save(encoded, "JPEG", quality=86, subsampling=0)
        if 768 * 1024 < encoded.tell() < 1024 * 1024:
            frame.raw = bytearray(image.convert("RGBA").tobytes("raw", "BGRA"))
            print("Legacy JPEG fixture bytes", encoded.tell())
            return display
    raise AssertionError("expected a first JPEG above the old 768 KiB queue limit")


class LoopbackPipe:
    """Pair GET and POST in either order, optionally delaying small video chunks."""

    def __init__(self, profile, scenario):
        self.scenario = scenario
        self.video_stream = None
        self.streams = 0
        self.withheld = 0
        self.inbox = "/fd-remote2-" + room(profile.username, profile.password)
        self.messages = []
        self.hello_ids = set()
        self.receivers = defaultdict(asyncio.Queue)
        self.handlers = set()
        self.errors = []
        self.chunks = 0

    async def __aenter__(self):
        self.server = await asyncio.start_server(self.handle, "127.0.0.1", 0)
        self.base = f"http://127.0.0.1:{self.server.sockets[0].getsockname()[1]}/"
        return self

    async def __aexit__(self, *_):
        self.server.close()
        await self.server.wait_closed()
        tasks = list(self.handlers)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    def drop_video(self):
        # Cut both sockets at the proxy, leaving the original signaling path
        # available for new requests. Do not invoke the app's reconnect logic.
        download, upload = self.video_stream
        self.video_stream = None
        download.transport.abort()
        upload.transport.abort()
        # Release the host's outstanding control polls on the old stream too.
        for path, waiting in self.receivers.items():
            if path.startswith("/fd3-"):
                while not waiting.empty():
                    writer, done = waiting.get_nowait()
                    writer.transport.abort()
                    if not done.done():
                        done.set_result(None)

    async def handle(self, reader, writer):
        task = asyncio.current_task()
        self.handlers.add(task)
        try:
            header = await reader.readuntil(b"\r\n\r\n")
            first, *lines = header[:-4].decode("latin1").split("\r\n")
            method, path, _ = first.split()
            headers = {}
            for line in lines:
                name, value = line.split(":", 1)
                headers[name.lower()] = value.strip()
            if method == "GET":
                done = asyncio.get_running_loop().create_future()
                self.receivers[path].put_nowait((writer, done))
                await done
                return
            if method == "POST":
                target, done = await self.receivers[path].get()
                if headers.get("transfer-encoding", "").lower() == "chunked":
                    self.video_stream = (target, writer)
                    self.streams += 1
                try:
                    await self.transfer(path, reader, headers, target)
                finally:
                    if not done.done():
                        done.set_result(None)
                if (
                    self.scenario == "slow-control"
                    and path.startswith("/fd3-")
                    and path.endswith("-1")
                ):
                    # The host has received the body. Never return a receipt:
                    # the browser must cancel this POST on encrypted confirmation.
                    self.withheld += 1
                    await reader.read()
                    return
                receipt = b"Sent successfully"
            else:
                assert method == "OPTIONS"
                receipt = b""
            writer.write(HEADERS + b"Content-Type: text/plain\r\n\r\n" + receipt)
            await writer.drain()
        except (ConnectionError, asyncio.IncompleteReadError):
            pass  # Normal abort when the browser closes the long-lived GET.
        except Exception as exc:
            self.errors.append(exc)
        finally:
            writer.close()
            self.handlers.discard(task)

    async def transfer(self, path, reader, headers, target):
        content_type = headers.get("content-type", "application/octet-stream")
        target.write(HEADERS + f"Content-Type: {content_type}\r\n".encode())
        if headers.get("transfer-encoding", "").lower() != "chunked":
            body = await reader.readexactly(int(headers["content-length"]))
            if path == self.inbox:
                self.messages.append(body[:1].decode("ascii"))
                if body.startswith(b"H"):
                    self.hello_ids.add(body[1:33])
            target.write(f"Content-Length: {len(body)}\r\n\r\n".encode() + body)
            await target.drain()
            return
        assert "Chrome/" not in headers.get("user-agent", ""), "streaming browser POST"
        target.write(b"Transfer-Encoding: chunked\r\n\r\n")
        await target.drain()
        pending = bytearray()
        first_frame = True

        async def emit(chunk):
            target.write(f"{len(chunk):x}\r\n".encode() + chunk + b"\r\n")
            await target.drain()
            if chunk:
                self.chunks += 1

        while True:
            size = int((await reader.readuntil(b"\r\n")).split(b";")[0], 16)
            data = await reader.readexactly(size)
            assert await reader.readexactly(2) == b"\r\n"
            if not size:
                await emit(b"")
                return
            if self.scenario == "reconnect" and self.streams == 1:
                # The initial download fails before there is a ticket at all.
                self.drop_video()
                return
            if self.scenario == "reconnect" and self.streams == 3:
                # Lose the replacement ticket after the first screen was
                # decoded and acknowledged during the recovery handshake.
                if not first_frame:
                    self.drop_video()
                    return
                first_frame = False
            if self.scenario == "large-first":
                # Never forward a partial block, even on the first frame.
                pending.extend(data)
                boundary = 64 * 1024
                ready = len(pending) // boundary * boundary
                if ready:
                    await emit(bytes(pending[:ready]))
                    del pending[:ready]
                continue
            if self.scenario != "buffered":
                await emit(data)
                continue
            # HTTP chunk boundaries need not match encrypted frame boundaries.
            pending.extend(data)
            if first_frame:
                if len(pending) < 4:
                    continue
                end = 4 + int.from_bytes(pending[:4], "big")
                if len(pending) < end:
                    continue
                await emit(bytes(pending[:end]))
                del pending[:end]
                first_frame = False
            if len(pending) >= BLOCK:
                await emit(bytes(pending))
                pending.clear()


SIMULATE = r"""
    const Peer = window.RTCPeerConnection
    window.peerCount = 0
    window.stunPlans = []
    window.droppedPeers = []
    window.RTCPeerConnection = class extends Peer {
      constructor(cfg) {
        // Record the intended servers but never send a STUN packet to them.
        window.stunPlans.push(cfg.iceServers.flatMap(s => s.urls))
        super({...cfg, iceServers: []})
        this.testPeer = ++window.peerCount
      }
      get localDescription() {
        const d = super.localDescription
        if (!d) return d
        // Keep the host's ICE checks on loopback, including mDNS candidates.
        const sdp = scenario === 'no-ice'
          ? d.sdp.replace(/^a=candidate:.*\r?\n/gm, '')
          : d.sdp.replace(/^(a=candidate:\S+ \d+ \S+ \d+ )\S+/gm,
                          (_, prefix) => prefix + '127.0.0.1')
        return {type: d.type, sdp}
      }
      async setRemoteDescription(...args) {
        if (scenario === 'relay-only' || (scenario === 'retry-success' && this.testPeer === 2)) {
          return super.setRemoteDescription(...args)
        }
        window.droppedPeers.push(this.testPeer)
      }
    }
    if (scenario === 'no-h264' || scenario === 'buffered') {
      const capabilities = RTCRtpReceiver.getCapabilities.bind(RTCRtpReceiver)
      RTCRtpReceiver.getCapabilities = kind => {
        const result = capabilities(kind)
        result.codecs = result.codecs.filter(c => c.mimeType.toLowerCase() !== 'video/h264')
        return result
      }
    }
    for (const name of ['VideoDecoder', 'VideoEncoder', 'EncodedVideoChunk']) {
      Object.defineProperty(window, name, {value: undefined})
    }
    window.streamUpload = false
    window.dropped = 0
    const fetchLocal = window.fetch.bind(window)
    if (scenario === 'slow-control') {
      window.slow = { hello: 0, held: 0, delay: 0, appliedAt: null, abortedAt: null }
      // Timestamp the first authenticated video header that acknowledges POST 1.
      // Do not change the decrypted metadata or the application's delivery logic.
      const parse = JSON.parse
      JSON.parse = (...args) => {
        const data = parse(...args)
        if (Array.isArray(data) && Array.isArray(data[4]) &&
            Number.isSafeInteger(data[5]) && data[5] >= 1) {
          slow.appliedAt ??= performance.now()
        }
        return data
      }
    }
    window.fetch = (url, options) => {
      if (options?.body instanceof ReadableStream || options?.duplex === 'half') {
        window.streamUpload = true
        throw Error('Streaming browser uploads unavailable')
      }
      if (scenario === 'aborted' && options.method === 'POST' && url.includes('/fd3-')) {
        return Promise.reject(new DOMException('signal is aborted without reason', 'AbortError'))
      }
      if (scenario === 'buffered' && options.method === 'POST' && url.includes('/fd3-')) {
        if (url.endsWith('-1') && window.dropped === 0) {
          window.dropped++
          return Promise.reject(TypeError('request lost before delivery'))
        }
        if (url.endsWith('-2') && window.dropped === 1) {
          window.dropped++
          return fetchLocal(url, options).then(() => {throw TypeError('reply lost after delivery')})
        }
      }
      if (scenario === 'slow-control' && options.method === 'POST' && url.includes('/fd3-')) {
        const { signal } = options
        if (url.endsWith('-0')) {
          slow.hello++
          const start = performance.now()
          return new Promise((resolve, reject) => {
            const cancel = () => {
              clearTimeout(timer)
              reject(new DOMException('signal is aborted without reason', 'AbortError'))
            }
            const timer = setTimeout(() => {
              signal.removeEventListener('abort', cancel)
              slow.delay = performance.now() - start
              resolve(fetchLocal(url, options))
            }, 5100)
            if (signal.aborted) cancel()
            else signal.addEventListener('abort', cancel, {once: true})
          })
        }
        if (url.endsWith('-1')) {
          slow.held++
          signal.addEventListener('abort', () => {
            slow.abortedAt ??= performance.now()
          }, {once: true})
        }
      }
      return fetchLocal(url, options)
    }
"""


async def expect_frame(page, index, surface_id="#relayScreen"):
    """Check actual decoded pixels as well as the display acknowledgement."""
    button = page.locator(f'#display button[data-display="{index}"]')
    await expect(button).to_have_attribute("aria-pressed", "true")
    await expect(button).to_be_enabled()
    canvas = page.locator(surface_id)
    for _ in range(100):
        red, _, blue, _ = await canvas.evaluate("""surface => {
            if (surface.tagName === 'VIDEO' && surface.readyState < 2) return [0, 0, 0, 0]
            const ctx = document.createElement('canvas').getContext('2d')
            const x = (surface.videoWidth || surface.width) >> 1
            const y = (surface.videoHeight || surface.height) >> 1
            ctx.drawImage(surface, x, y, 1, 1, 0, 0, 1, 1)
            return [...ctx.getImageData(0,0,1,1).data]
        }""")
        # DualDisplay supplies red on screen 1 and blue on the primary.
        if (red - blue if index == 1 else blue - red) > 50:
            return
        await asyncio.sleep(0.05)
    raise AssertionError(f"no decoded pixels from display {index}")


async def wait_for_ticket(page):
    for _ in range(80):
        if await page.evaluate("!!active?.resume?.ticket"):
            return
        await asyncio.sleep(0.05)
    raise AssertionError("no reconnect ticket within 4s of the first frame")


async def expect_attempts(page, pipe, scenario):
    retry = scenario in RETRY
    sessions = 4 if scenario == "reconnect" else 2 if retry else 1
    assert pipe.messages == ["H", "L", "O"] * sessions, pipe.messages
    assert len(pipe.hello_ids) == sessions
    peers = 0 if scenario in FORCED else 2 if retry else 1
    assert await page.evaluate("window.peerCount") == peers
    if retry:
        dropped = await page.evaluate("window.droppedPeers")
        assert dropped == ([1] if scenario == "retry-success" else [1, 2]), dropped
        first, second = await page.evaluate("window.stunPlans")
        assert "stun:stun.cloudflare.com:3478" in first, first
        assert any(url.endswith(".google.com:19302") for url in second), second
        assert first != second
        assert pipe.streams == (1 if scenario == "timeout" else 0)


async def viewer(browser, pipe, profile, device, scenario):
    page = await browser.new_page(
        viewport={"width": 390, "height": 820}, is_mobile=True, has_touch=True
    )
    page.set_default_timeout(5000)
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    html = (Path(__file__).parent / "docs/index.html").read_text(encoding="utf8")
    forced = scenario in FORCED
    entry = pipe.base + ("?relay=1" if forced else "")

    async def local_only(route):
        if route.request.url == entry:
            await route.fulfill(
                content_type="text/html; charset=utf-8",
                body=html.replace("https://ppng.io/", pipe.base),
            )
        elif route.request.url.startswith(pipe.base):
            await route.continue_()
        else:
            errors.append("blocked unexpected external browser request")
            await route.abort()

    try:
        await page.route("**/*", local_only)
        await page.add_init_script(f"const scenario = '{scenario}';\n" + SIMULATE)
        await page.goto(entry)
        if scenario == "relay-only":
            assert await page.evaluate("""typeof RTCPeerConnection === 'function' &&
                RTCRtpReceiver.getCapabilities('video').codecs.some(
                    c => c.mimeType.toLowerCase() === 'video/h264')""")
        await page.fill("#username", profile.username)
        await page.fill("#password", profile.password)
        if scenario == "retry-success":
            await expect(page.locator("#screen")).to_be_visible(timeout=42000)
            await expect_frame(page, 2, "#screen")
            await expect(page.locator("#route")).to_contain_text("直连")
            await expect(page.locator("#relayScreen")).to_be_hidden()
            assert await page.evaluate(
                "!active.relay && active.pc.connectionState === 'connected'"
            )
            await page.tap("#bye")
            await expect(page.locator("#gate")).to_be_visible()
            assert await page.evaluate("active === null")
            await expect_attempts(page, pipe, scenario)
            assert not errors and not pipe.errors, (errors, pipe.errors)
            print("PASS second WebRTC attempt, decoded H.264 and clean disconnect")
            return
        if scenario == "direct-failed":
            status = page.locator("#status")
            await expect(page.locator("#go")).to_be_visible(timeout=42000)
            await expect(status).to_contain_text("未提供 STUN 映射地址")
            await expect(status).to_contain_text("仅直连")
            await expect(page.locator("#gate")).to_be_visible()
            assert "请更新" not in await page.inner_text("body")
            assert await page.evaluate("active === null")
            await expect_attempts(page, pipe, scenario)
            device.apply.assert_not_called()
            for field in ("#username", "#password"):
                await expect(page.locator(field)).to_be_editable()
            await expect(page.locator("#go")).to_be_enabled()
            assert not errors and not pipe.errors, (errors, pipe.errors)
            print("PASS direct-only failure, STUN diagnostic, ready to log in again")
            return
        if scenario == "aborted":
            await expect(page.locator("#status")).to_contain_text("中继握手超时")
            assert await page.evaluate("active === null")
            assert "aborted" not in await page.inner_text("body")
            device.apply.assert_not_called()
            await expect_attempts(page, pipe, scenario)
            print("PASS aborted relay request reports a handshake timeout")
            return
        canvas = page.locator("#relayScreen")
        timeout = {"large-first": 9000, "timeout": 42000}.get(scenario, 20000)
        await expect(canvas).to_be_visible(timeout=timeout)
        await expect(page.locator("#route")).to_contain_text("中继")
        reason = {
            "timeout": "未提供 STUN 映射地址",
            "no-ice": "未找到 WebRTC 网络地址",
            "no-h264": "未启用 H.264",
            "buffered": "未启用 H.264",
        }.get(scenario, "已跳过直连")
        await expect(page.locator("#result")).to_contain_text(reason)
        await expect_frame(page, 2)
        if scenario == "reconnect":
            await wait_for_ticket(page)
            assert await page.evaluate("!active.retryLogin")
            await page.evaluate("() => { window.oldChannel = active.channel }")
            pipe.drop_video()
            await expect_recovery(page, timeout=20000)
            await expect_frame(page, 2)
            await wait_for_ticket(page)
            assert await page.evaluate(
                "active.channel !== oldChannel && active.relay && !!active.attempt"
            )
            assert pipe.video_stream is not None
            await canvas.tap()
        if scenario == "slow-control":
            for _ in range(60):
                slow = await page.evaluate("window.slow")
                if slow["abortedAt"] is not None:
                    break
                await asyncio.sleep(0.05)
            assert slow["hello"] == 1 and slow["delay"] >= 5000, slow
            assert slow["held"] == pipe.withheld == 1, slow
            assert slow["appliedAt"] is not None and slow["abortedAt"] is not None, slow
            assert 0 <= slow["abortedAt"] - slow["appliedAt"] < 1500, slow
            await expect(page.locator("#gate")).to_be_hidden()
            await expect(canvas).to_be_visible()
        if scenario in ("buffered", "large-first"):
            # The first picture alone cannot prove that small authenticated
            # replies still arrive once the desktop has become static.
            await page.evaluate("() => { window.idleSession = active }")
            if scenario == "large-first":
                await wait_for_ticket(page)
            await page.wait_for_timeout(16000)
            assert await page.evaluate("""active === window.idleSession &&
                !!active?.resume?.ticket && Number.isFinite(active.rtt) &&
                !active.holding && active.confirmed > active.opened""")
            if scenario == "buffered":
                assert await page.evaluate("window.dropped === 2")
            else:
                # Live heartbeats alone cannot establish that the full
                # desktop continues to refine on a congested transport.
                assert await page.evaluate("active.relayFrames >= 3")
            await expect(page.locator("#gate")).to_be_hidden()
            await expect(canvas).to_be_visible()
            await expect(page.locator("#rtt")).to_contain_text("ms")
            assert pipe.messages == ["H", "L", "O"], pipe.messages
            await canvas.tap()
        await page.tap('#display button[data-display="1"]')
        await expect_frame(page, 1)
        await canvas.tap()
        await page.tap("#keys")
        await page.fill("#typed", "你好 Linux")
        await page.press("#typed", "Enter")
        for _ in range(100):
            calls = [call.args for call in device.apply.call_args_list]
            if (["text", "你好 Linux"],) in calls:
                break
            await asyncio.sleep(0.05)
        assert (["text", "你好 Linux"],) in calls, calls
        clicks = [
            (args[0][3], args[1]["left"])
            for args in calls
            if args[0][0] == "mouse" and args[0][3] in ("down", "up")
        ]
        expected = []
        if scenario in ("buffered", "large-first", "reconnect"):
            expected = [("down", 1280), ("up", 1280)]
        assert clicks == expected + [("down", 0), ("up", 0)], clicks
        assert pipe.chunks >= 2 and not await page.evaluate("window.streamUpload")
        if scenario == "slow-control":
            # Outlast both retry backoffs before checking for duplicate requests.
            await page.wait_for_timeout(1100)
            slow = await page.evaluate("window.slow")
            assert slow["hello"] == slow["held"] == 1, slow
        await page.tap("#bye")
        await expect(page.locator("#gate")).to_be_visible()
        assert await page.evaluate("active === null")
        await expect_attempts(page, pipe, scenario)
        assert not errors and not pipe.errors, (errors, pipe.errors)
        print("PASS", scenario, "public relay, mobile displays, tap, IME, disconnect")
    except Exception:
        print("Relay diagnostics", pipe.messages, pipe.chunks, errors, pipe.errors)
        print(await page.inner_text("body"))
        raise
    finally:
        await page.close()


async def main(scenario):
    profile = Profile("Mobile-Relay", "012345")
    device = Mock(spec=["apply", "release"])

    def fake_factory(*args, **kwargs):
        screen = RelayScreen(*args, **kwargs)
        screen.grabber = large_desktop() if scenario == "large-first" else DualDisplay()
        return screen

    async with (
        LoopbackPipe(profile, scenario) as pipe,
        async_playwright() as pw,
    ):
        browser = await pw.chromium.launch(
            channel="chrome",
            headless=True,
            args=[
                "--disable-background-networking",
                "--disable-sync",
                "--disable-extensions",
                "--no-proxy-server",
                "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1",
            ],
        )
        with (
            patch("desktop.signaling.PIPE", pipe.base),
            patch("desktop.relay.PIPE", pipe.base),
            patch("desktop.relay.RelayScreen", fake_factory),
            # The WebRTC attempt prepares its own grabber before ICE fails.
            patch("mss.MSS", side_effect=lambda **kwargs: DualDisplay()),
            patch(
                "desktop.peer.new_peer",
                side_effect=lambda *a, **kw: new_peer(stun=None),
            ) as peer_factory,
            patch.object(
                host, "connect_viewer", wraps=host.connect_viewer
            ) as negotiate,
            patch("aioice.ice.get_host_addresses", return_value=["127.0.0.1"]),
            patch("urllib.request.getproxies", return_value={}),
        ):
            settings = Settings(direct=scenario == "direct-failed")
            runner = asyncio.create_task(host.serve(device, profile, settings))
            try:
                await viewer(browser, pipe, profile, device, scenario)
                if scenario in RETRY:
                    assert peer_factory.call_count == 2
                    offers = [
                        call.args[2].splitlines() for call in negotiate.await_args_list
                    ]
                    assert ["a=x-fd-retry:1" in lines for lines in offers] == [
                        True,
                        False,
                    ]
                    assert all("a=x-fd-https:1" in lines for lines in offers)
                else:
                    peer_factory.assert_not_called()
            finally:
                runner.cancel()
                await asyncio.gather(runner, return_exceptions=True)
                await browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    flags = parser.add_mutually_exclusive_group()
    for option in (
        "direct-failed",
        "retry-success",
        "no-ice",
        "no-h264",
        "buffered",
        "relay-only",
        "slow-control",
        "aborted",
        "large-first",
        "reconnect",
    ):
        flags.add_argument(
            "--" + option, dest="scenario", action="store_const", const=option
        )
    parser.set_defaults(scenario="timeout")
    asyncio.run(main(parser.parse_args().scenario))
