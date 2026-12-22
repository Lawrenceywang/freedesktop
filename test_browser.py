"""Loopback-only Chrome interop with synthetic frames, no desktop or STUN access."""

import asyncio
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from playwright.async_api import async_playwright, expect

import host
from desktop.access import Profile
from desktop.envelope import room
from desktop.peer import new_peer, share
from desktop.signaling import Settings
from desktop.video import Screen


class DualDisplay:
    """MSS-compatible desktop, with the primary screen on the right."""

    monitors = [
        dict(left=0, top=0, width=3200, height=1080),
        dict(left=0, top=0, width=1280, height=720, is_primary=False),
        dict(left=1280, top=0, width=1920, height=1080, is_primary=True),
    ]

    def __init__(self):
        self.frames = {}

    def grab(self, region):
        w, h = region["width"], region["height"]
        if w not in self.frames:
            pixel = {
                1280: b"\x22\x22\xaa\xff",
                1920: b"\xaa\x88\x22\xff",
                3200: b"\x44\x88\x33\xff",
            }[w]
            self.frames[w] = SimpleNamespace(
                size=(w, h), width=w, height=h, raw=bytearray(pixel) * (w * h)
            )
        return self.frames[w]

    def close(self):
        self.frames.clear()


async def drag(page, mobile, start, end):
    if not mobile:
        await page.mouse.move(*start)
        await page.mouse.down()
        await page.mouse.move(*end, steps=5)
        await page.mouse.up()
        return
    client = await page.context.new_cdp_session(page)
    try:
        for kind, point in (
            ("touchStart", start),
            ("touchMove", end),
            ("touchEnd", None),
        ):
            touches = [{"x": point[0], "y": point[1], "id": 1}] if point else []
            await client.send(
                "Input.dispatchTouchEvent", {"type": kind, "touchPoints": touches}
            )
    finally:
        await client.detach()


async def expect_display(page, index):
    """Wait for both the host's selection confirmation and decoded video."""
    group = page.locator('#display[role="group"]')
    selected = group.locator(f'button[data-display="{index}"]')
    await expect(selected).to_have_attribute("aria-pressed", "true")
    await expect(selected).to_be_enabled()
    await expect(group.locator('button[aria-pressed="true"]')).to_have_count(1)
    width, height = {1: (1280, 720), 0: (1920, 648), 2: (1920, 1080)}[index]
    screen = page.locator("#screen")
    await expect(screen).to_have_js_property("videoWidth", width)
    await expect(screen).to_have_js_property("videoHeight", height)
    for monitor in (1, 2):
        button = group.locator(f'button[data-display="{monitor}"]')
        await expect(button).to_be_visible()
        await expect(button).to_be_in_viewport(ratio=0.99)
    assert await page.evaluate(
        "Math.max(document.body.scrollWidth, document.documentElement.scrollWidth) <= innerWidth"
    )


async def switch_display(page, index, mobile=False):
    button = page.locator(f'#display button[data-display="{index}"]')
    await expect(button).to_be_enabled()
    if mobile:
        await button.tap()
    else:
        await button.click()
    await expect_display(page, index)


async def displays(page, mobile, device):
    """Check display routing, native-pixel panning and remote input after a pan."""
    screen = page.locator("#screen")
    await page.select_option("#mode", "2")
    await expect_display(page, 2)
    click = page.tap if mobile else page.click

    def buttons(since):
        return [
            call.args
            for call in device.apply.call_args_list[since:]
            if call.args[0][0] == "mouse" and call.args[0][3] in ("down", "up")
        ]

    async def wait_for_buttons(since, count):
        for _ in range(100):
            if len(buttons(since)) >= count:
                return buttons(since)
            await asyncio.sleep(0.02)
        raise AssertionError(f"Missing pointer events: {buttons(since)}")

    for index in (1, 0, 2):
        await switch_display(page, index, mobile)
        if index == 0:
            await page.select_option("#mode", "3")
            await expect(screen).to_have_js_property("videoWidth", 2560)
            await page.select_option("#mode", "2")
            await expect_display(page, index)
        since = device.apply.call_count
        await click("#screen")
        actions = await wait_for_buttons(since, 2)
        assert [event[3] for event, _ in actions] == ["down", "up"], actions
        for _, region in actions:
            assert all(
                region[k] == DualDisplay.monitors[index][k]
                for k in ("left", "top", "width", "height")
            ), region

    await click("#zoom")
    await expect(screen).to_have_css("width", "1920px")
    await expect(screen).to_have_css("height", "1080px")
    viewport = page.locator("#viewport")
    box = await viewport.bounding_box()
    x = round(box["x"] + box["width"] / 2)
    y = round(box["y"] + box["height"] / 2)
    await click("#pan")
    since = device.apply.call_count
    await drag(page, mobile, (x, y), (x - 80, y - 60))
    await click("#pan")
    offset = await viewport.evaluate("v => [v.scrollLeft, v.scrollTop]")
    assert all(value > 0 for value in offset), offset
    assert not buttons(since), "local pan sent a remote click"
    rect = await screen.bounding_box()
    if mobile:
        await page.touchscreen.tap(x, y)
    else:
        await page.mouse.click(x, y)
    end = (x + 65, y + 40)
    await drag(page, mobile, (x, y), end)
    actions = await wait_for_buttons(since, 4)
    assert [event[3] for event, _ in actions] == ["down", "up", "down", "up"], actions
    for (event, region), (px, py) in zip(actions, [(x, y)] * 3 + [end]):
        assert region["left"] == 1280
        assert abs(event[1] * 1920 - (px - rect["x"])) < 2, event
        assert abs(event[2] * 1080 - (py - rect["y"])) < 2, event
    await click("#zoom")
    await expect(page.locator("#pan")).to_be_hidden()
    print("PASS dual displays, 1:1 pan, click and drag", "touch" if mobile else "mouse")


async def expect_recovery(page, timeout=10000):
    """A dropped transport must show recovery without returning to sign-in."""
    overlay = page.locator("#recovering")
    gate = page.locator("#gate")
    await expect(overlay).to_be_visible(timeout=3500)
    await expect(gate).to_be_hidden()
    await expect(overlay.locator("#recoveryReason")).to_be_visible()
    await expect(overlay.locator("#recoveryStatus")).to_be_visible()
    await expect(overlay.locator("#stopRecovery")).to_be_enabled()
    await expect(overlay).to_be_hidden(timeout=timeout)
    await expect(gate).to_be_hidden()
    await expect(page.locator("#room")).to_be_visible()


async def interruptions(page, device):
    """Inject message loss on real SCTP channels and make sure input fails closed."""
    await page.evaluate("""() => {
        window.originalPeer = active.pc
        window.loss = 'pong'
        for (const ch of [active.channel,active.motion]) {
            const receive = ch.onmessage
            ch.onmessage = event => {
                const kind = JSON.parse(event.data)[0]
                if (kind === 'pong' && loss) return
                if (kind === 'pulse' && loss === 'both') return
                receive(event)
            }
        }
    }""")
    await page.wait_for_timeout(8500)
    assert await page.evaluate(
        "active?.pc === originalPeer && !active.holding && !!active.resume"
    )
    print("PASS missing ordered pongs for 8 s")

    await page.keyboard.down("Shift")
    await page.wait_for_timeout(100)
    before = device.release.call_count
    await page.evaluate("window.loss = 'both'")
    await expect(page.locator("#toggle")).to_be_disabled(timeout=5500)
    await page.wait_for_timeout(200)
    assert device.release.call_count > before
    await page.keyboard.up("Shift")
    await page.wait_for_timeout(4100)
    assert await page.evaluate("active?.pc === originalPeer && active.holding")
    await page.evaluate("window.loss = ''")
    await expect(page.locator("#toggle")).to_be_enabled(timeout=3000)
    await expect(page.locator("#toggle")).to_have_text("暂停控制")
    assert await page.evaluate("active?.pc === originalPeer")
    print("PASS short two-channel interruption and input release")

    await page.evaluate("""() => {
        Object.defineProperty(document, 'hidden', {value: true, configurable: true})
        document.dispatchEvent(new Event('visibilitychange'))
        clearInterval(active.watch)
    }""")
    await page.wait_for_timeout(7200)
    assert await page.evaluate(
        "active?.pc === originalPeer && performance.now() - active.confirmed < 4000"
    )
    await page.evaluate("""() => {
        delete document.hidden
        document.dispatchEvent(new Event('visibilitychange'))
    }""")
    await expect(page.locator("#toggle")).to_have_text("恢复控制")
    print("PASS background pause and host-initiated heartbeat with timer stopped")

    # A fresh host initially announces screen 2. Wait until the old connection
    # has confirmed screen 1, then verify the new one restores it without a click.
    await switch_display(page, 1)
    await page.evaluate("active.channel.close()")
    await expect_recovery(page)
    await expect(page.locator("#toggle")).to_have_text("恢复控制")
    assert await page.evaluate("active.pc !== originalPeer && active.attempt === 1")
    await expect_display(page, 1)
    since = device.apply.call_count
    await page.click("#toggle")
    await page.click("#screen")
    await page.keyboard.press("x")
    for _ in range(100):
        calls = device.apply.call_args_list[since:]
        if any(c.args[0] == ["key", "KeyX", False] for c in calls):
            break
        await asyncio.sleep(0.02)
    clicks = [
        c.args[1] for c in calls if c.args[0][0] == "mouse" and c.args[0][3] == "down"
    ]
    assert len(clicks) == 1, clicks
    assert clicks[0]["left"] == 0 and clicks[0]["width"] == 1280, clicks
    keys = [c.args[0] for c in calls if c.args[0][:2] == ["key", "KeyX"]]
    assert keys == [["key", "KeyX", True], ["key", "KeyX", False]], keys
    await switch_display(page, 2)
    print("PASS reconnect restores non-primary display, no PIN or duplicate input")


async def viewer(browser, url, mobile, device, profile):
    page = await browser.new_page(
        viewport={"width": 390, "height": 820}
        if mobile
        else {"width": 1366, "height": 768},
        is_mobile=mobile,
        has_touch=mobile,
    )
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: print(m.text) if m.type == "error" else None)
    await page.add_init_script("""
        const Peer = window.RTCPeerConnection
        window.RTCPeerConnection = class extends Peer {
          constructor(cfg) { super({...cfg, iceServers: []}) }
        }
    """)
    try:
        await page.goto(url)
        assert await page.locator("#join input:not([type=checkbox])").count() == 2
        await expect(page.locator("#remember")).not_to_be_checked()
        if mobile and os.getenv("FD_MOBILE_SCREENSHOT"):
            await page.screenshot(path=os.environ["FD_MOBILE_SCREENSHOT"])
        await page.fill("#username", profile.username.lower())
        if not mobile:
            await page.fill("#password", "000001")
            await expect(page.locator("#status")).to_contain_text("密码错误")
            device.apply.assert_not_called()
        await page.fill("#password", profile.password)
        await expect(page.locator("video")).to_have_js_property(
            "videoWidth", 1920, timeout=15000
        )
        assert "#" not in page.url
        assert await page.is_visible("#room")
        assert await page.evaluate("document.body.scrollWidth <= innerWidth")
        await displays(page, mobile, device)
        device.reset_mock()
        if mobile:
            await page.tap("#screen")
            await page.tap("#keys")
            await page.fill("#typed", "你好 Linux")
            await page.press("#typed", "Enter")
            await page.tap("#hideKeys")
            client = await page.context.new_cdp_session(page)
            box = await page.locator("#screen").bounding_box()
            y = round(box["y"] + box["height"] / 2)
            for kind, dy in [("touchStart", 0), ("touchMove", 45), ("touchEnd", None)]:
                touches = (
                    []
                    if dy is None
                    else [{"x": x, "y": y + dy, "id": x} for x in (100, 160)]
                )
                await client.send(
                    "Input.dispatchTouchEvent", {"type": kind, "touchPoints": touches}
                )
            await page.wait_for_timeout(250)
            events = [call.args[0] for call in device.apply.call_args_list]
            assert ["text", "你好 Linux"] in events, events
            assert any(e[0] == "scroll" for e in events), events
            assert (
                len([e for e in events if e[0] == "mouse" and e[3] == "down"]) == 1
            ), events
        else:
            await page.click("#screen")
            await page.keyboard.press("e")
            await page.mouse.move(380, 280)
            await page.wait_for_timeout(200)
            events = [call.args[0] for call in device.apply.call_args_list]
            assert ["key", "KeyE", True] in events and [
                "key",
                "KeyE",
                False,
            ] in events, events
            assert any(e[0] == "mouse" and e[3] == "move" for e in events)
            await interruptions(page, device)
            await page.click("#metrics")
            await page.click("#probe")
            await expect(page.locator("#result")).to_contain_text("P95", timeout=9000)
            print(await page.inner_text("#result"))
            await page.click("#dismiss")
            for mode, width in [("0", 960), ("1", 1280), ("2", 1920)]:
                await page.select_option("#mode", mode)
                await expect(page.locator("video")).to_have_js_property(
                    "videoWidth", width
                )
        assert any(e[0] == "mouse" and e[3] == "up" for e in events)
        await page.click("#bye")
        await page.wait_for_selector("#gate")
        await page.wait_for_timeout(800)
        assert await page.evaluate("active === null")
        assert not errors, errors
        print("PASS", "touch + IME" if mobile else "mouse + keyboard + probe")
    except Exception:
        print("Page", await page.inner_text("body"), errors)
        raise
    finally:
        await page.close()


async def public_login(browser, profile):
    from desktop.access import Login

    login = Login(profile)
    calls = []

    def reply(url, wire):
        assert url.endswith("fd-remote2-" + room(profile.username, profile.password))
        calls.append(wire[0])
        return login.handle(wire, ())[1]

    page = await browser.new_page()
    try:
        await page.expose_function("mockPipe", reply)
        await page.add_init_script("""
            let reply, listening
            window.fetch = async (url, options) => {
              if (options.method === 'POST') {
                reply = window.mockPipe(url, options.body)
                await new Promise((resolve, reject) => {
                  const timer = setTimeout(() => reject(Error('No concurrent reply reader')), 1500)
                  listening = () => { clearTimeout(timer); resolve() }
                })
                return new Response('Sent successfully')
              }
              listening()
              return new Response(await reply)
            }
        """)
        await page.goto(Path(__file__).with_name("freedesktop.html").resolve().as_uri())
        await page.evaluate(
            "([id,pin]) => login(id,pin,new AbortController().signal).then(x=>x.ice)",
            [profile.username, profile.password],
        )
        assert calls == ["H", "L"]
        print("PASS public controller with local signaling mock")
    finally:
        await page.close()


async def main():
    token = os.urandom(24).hex()
    server = await asyncio.create_subprocess_exec(
        "node",
        "server/broker.mjs",
        cwd=Path(__file__).resolve().parent,
        env={"PATH": os.environ["PATH"], "PORT": "0", "FD_HOST_TOKEN": token},
        stdout=asyncio.subprocess.PIPE,
    )
    runner = None
    try:
        port = int((await server.stdout.readline()).split()[-1])
        settings = Settings(f"http://127.0.0.1:{port}", token)
        profile = Profile("Dev-Linux", "012345")
        device = Mock()

        def synthetic():
            screen = Screen()
            screen.grabber = DualDisplay()
            return screen

        async def session(*args, **kwargs):
            await share(*args, **kwargs, source=synthetic)

        async with async_playwright() as pw:
            browser = await pw.chromium.launch(
                channel="chrome",
                headless=True,
                args=[
                    "--disable-background-networking",
                    "--disable-sync",
                    "--disable-extensions",
                ],
            )
            try:
                await public_login(browser, profile)
                with (
                    patch("desktop.peer.share", session),
                    patch("desktop.peer.new_peer", lambda _: new_peer(stun=None)),
                    patch("aioice.ice.get_host_addresses", return_value=["127.0.0.1"]),
                ):
                    runner = asyncio.create_task(host.serve(device, profile, settings))
                    for mobile in (False, True):
                        device.reset_mock()
                        await viewer(browser, settings.site, mobile, device, profile)
            finally:
                await browser.close()
    finally:
        if runner:
            runner.cancel()
            await asyncio.gather(runner, return_exceptions=True)
        server.terminate()
        await server.wait()


if __name__ == "__main__":
    asyncio.run(main())
