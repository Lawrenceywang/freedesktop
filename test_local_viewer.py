"""End-to-end self-view check in a private 3200x900 Xvfb framebuffer.

The browser is a real X11 client of the *same* display being captured.
Only a loopback broker and disposable login are used. Never inject XTEST.
"""

import asyncio
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parent


async def run():
    from Xlib import display, X
    from playwright.async_api import async_playwright, expect
    from desktop.access import Profile
    from desktop.peer import new_peer
    from desktop.signaling import Settings
    import host

    home = Path.home()
    if not home.name.startswith("fd-mirror-") or not Path(
        os.environ["XAUTHORITY"]
    ).is_relative_to(home):
        raise RuntimeError("An isolated Xvfb display is required")
    d = display.Display()
    root = d.screen().root
    assert root.get_geometry().width == 3200
    root.change_attributes(background_pixel=0x356942)
    root.clear_area()
    d.sync()
    device = Mock(d=d, root=root)
    token = os.urandom(32).hex()
    broker = await asyncio.create_subprocess_exec(
        "node",
        "server/broker.mjs",
        cwd=ROOT,
        env={"PATH": os.environ["PATH"], "PORT": "0", "FD_HOST_TOKEN": token},
        stdout=asyncio.subprocess.PIPE,
    )
    runner = None
    try:
        port = int((await broker.stdout.readline()).split()[-1])
        settings = Settings(f"http://127.0.0.1:{port}", token)
        profile = Profile("LocalTest", Profile.new_password())
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(
                channel="chrome",
                headless=False,
                args=[
                    "--disable-background-networking",
                    "--disable-sync",
                    "--disable-extensions",
                    "--window-position=35,30",
                    "--window-size=1220,780",
                    "--ozone-platform=x11",
                ],
            )
            try:
                with (
                    patch("desktop.peer.new_peer", lambda _: new_peer(stun=None)),
                    patch("aioice.ice.get_host_addresses", return_value=["127.0.0.1"]),
                ):
                    runner = asyncio.create_task(host.serve(device, profile, settings))
                    page = await browser.new_page(no_viewport=True)
                    await page.add_init_script("""
                        const Peer=window.RTCPeerConnection
                        window.RTCPeerConnection=class extends Peer {
                          constructor(cfg) {super({...cfg,iceServers:[]})}
                        }
                    """)
                    await page.goto(settings.site)
                    await page.fill("#username", profile.username)
                    await page.fill("#password", profile.password)
                    await page.wait_for_selector("#room", timeout=15000)
                    left = page.locator('[data-display="1"]')
                    right = page.locator('[data-display="2"]')
                    await expect(left.locator(".local-screen")).to_be_visible()
                    await expect(right).to_have_attribute("aria-pressed", "true")
                    await expect(page.locator("video")).to_have_js_property(
                        "videoWidth", 1600
                    )
                    print("PASS viewer on screen 1, auto-selected screen 2")
                    await left.click()
                    await expect(left).to_have_attribute("aria-pressed", "true")
                    await expect(page.locator("#mirrorHint")).to_be_visible()
                    # Sample a pixel which would otherwise contain the browser's
                    # own green video. A masked rectangle is dark navy.
                    await page.wait_for_timeout(400)
                    rgb = await page.evaluate("""() => {
                      const c=document.createElement('canvas').getContext('2d')
                      c.drawImage(document.querySelector('video'),600,400,8,8,0,0,8,8)
                      return Array.from(c.getImageData(4,4,1,1).data).slice(0,3)
                    }""")
                    assert max(rgb) < 50, rgb
                    print(
                        "PASS explicit switch back masks the local browser in the decoded video"
                    )
                    atom = d.get_atom("_NET_WM_NAME")

                    def match(window):
                        title = window.get_property(atom, X.AnyPropertyType, 0, 24)
                        return title and b"[FD-" in title.value

                    viewer = next(w for w in root.query_tree().children if match(w))
                    viewer.configure(x=1650, y=30)
                    d.sync()
                    await expect(right.locator(".local-screen")).to_be_visible()
                    await expect(left.locator(".local-screen")).to_have_count(0)
                    await expect(page.locator("#mirrorHint")).to_be_hidden()
                    viewer.configure(x=35, y=30)
                    d.sync()
                    await expect(right).to_have_attribute("aria-pressed", "true")
                    print(
                        "PASS moving the viewer to the captured monitor switches away"
                    )
                    await page.click("#bye")
                    assert "[FD-" not in await page.title()
            finally:
                await browser.close()
    finally:
        if runner:
            runner.cancel()
            await asyncio.gather(runner, return_exceptions=True)
        broker.terminate()
        await broker.wait()
        d.close()


if __name__ == "__main__":
    if sys.argv[1:] == ["--child"]:
        asyncio.run(run())
    else:
        with tempfile.TemporaryDirectory(prefix="fd-mirror-") as tmp:
            env = {
                k: os.environ[k]
                for k in ("PATH", "PYTHONPATH", "PLAYWRIGHT_NODEJS_PATH")
                if k in os.environ
            }
            env.update(
                HOME=tmp,
                TMPDIR=tmp,
                LANG="C.UTF-8",
                NO_AT_BRIDGE="1",
                GSETTINGS_BACKEND="memory",
            )
            subprocess.run(
                [
                    "xvfb-run",
                    "-a",
                    "-s",
                    "-screen 0 3200x900x24",
                    "timeout",
                    "35s",
                    sys.executable,
                    "-B",
                    str(Path(__file__).resolve()),
                    "--child",
                ],
                env=env,
                cwd=tmp,
                check=True,
            )
