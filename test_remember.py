"""Offline Chrome regression for opt-in password storage across page versions."""

import asyncio
from pathlib import Path
import secrets

from playwright.async_api import async_playwright, expect

from desktop.access import Login, Profile
from desktop.envelope import room


SITE = "https://controller.invalid/freedesktop/"

# Keep the browser's real login and storage code. Supply a local-only offer
# without starting ICE, then fail negotiation after the host accepted the PIN.
OFFLINE = r"""
    window.RTCPeerConnection = class extends EventTarget {
      constructor() { super(); this.iceGatheringState = 'complete' }
      addTransceiver() { return {} }
      createDataChannel() { return {readyState: 'connecting'} }
      async createOffer() {
        return {type: 'offer', sdp: 'v=0\r\na=candidate:1 1 udp 1 127.0.0.1 9 typ host\r\n'}
      }
      async setLocalDescription(offer) { this.localDescription = offer }
      close() {}
    }
    window.addEventListener('DOMContentLoaded', () => {
      window.offers = 0
      window.roundTrip = (id, signal, kind, body = '') =>
        window.testHost(id.room, kind + id.sid + body)
      window.exchange = async () => {
        window.offers++
        return {error: 'negotiation'}
      }
    })
"""


async def check_remember(context):
    profile = Profile(
        "Test-" + secrets.token_hex(5), f"0{secrets.randbelow(100000):05d}"
    )
    host = Login(profile)
    expected_room = room(profile.username, profile.password)
    calls, errors = [], []

    def answer(destination, wire):
        calls.append(wire[0])
        assert destination == expected_room and wire[0] in ("H", "L")
        return host.handle(wire, ())[1]

    async def local_only(route):
        if route.request.url.startswith(SITE + "?v="):
            await route.fulfill(
                path=Path(__file__).parent / "docs/index.html",
                content_type="text/html; charset=utf-8",
            )
        else:
            errors.append("unexpected network request")
            await route.abort()

    await context.route("**/*", local_only)
    await context.expose_function("testHost", answer)
    await context.add_init_script(OFFLINE)

    async def visit(version):
        page = await context.new_page()
        page.on("pageerror", lambda error: errors.append(str(error)))
        await page.goto(SITE + "?v=" + str(version), wait_until="networkidle")
        return page

    async def check_form(page, saved):
        await expect(page.locator("#remember")).to_be_checked(checked=saved)
        await expect(page.locator("#username")).to_have_value(
            profile.username if saved else ""
        )
        await expect(page.locator("#password")).to_have_value("")
        await expect(page.locator("#password")).to_have_js_property(
            "required", not saved
        )
        await expect(page.locator("#forget")).to_be_visible(visible=saved)
        assert await page.evaluate("active === null && window.offers === 0")

    async def submit(page, reuse=False):
        before = len(calls)
        if reuse:
            await page.click("#go")
        else:
            await page.fill("#username", profile.username)
            await page.fill("#password", profile.password)
        await page.wait_for_function(
            "window.offers === 1 && active === null", timeout=10000
        )
        assert calls[before:] == ["H", "L"]
        await expect(page.locator("#status")).to_contain_text("协商")
        await expect(page.locator("#password")).to_have_value("")

    page = await visit(1)
    await check_form(page, False)
    await submit(page)
    await page.close()

    page = await visit(2)
    await check_form(page, False)
    await page.check("#remember")
    # Reject the login without sending any credential to an external service.
    await page.evaluate("""() => {
        const original = roundTrip
        window.roundTrip = (id, signal, kind, body) =>
            kind === 'L' ? 'E' : original(id, signal, kind, body)
    }""")
    await page.fill("#username", profile.username)
    await page.fill("#password", profile.password)
    await expect(page.locator("#status")).to_contain_text("密码错误")
    await page.reload(wait_until="networkidle")
    await check_form(page, False)
    assert calls.pop() == "H"
    await page.check("#remember")
    await submit(page)
    await expect(page.locator("#forget")).to_be_visible()
    assert await page.evaluate("""async () => {
        const [item] = await new Promise((resolve, reject) => {
            const request = indexedDB.open('freedesktop-logins')
            request.onerror = reject
            request.onsuccess = () => {
                const db = request.result
                const read = db.transaction('logins').objectStore('logins').getAll()
                read.onsuccess = () => resolve(read.result)
                db.close()
            }
        })
        return Object.keys(item).sort().join() === 'data,iv,key' &&
            item.data instanceof ArrayBuffer && item.key.extractable === false &&
            item.key.algorithm.name === 'AES-GCM' && item.iv.length === 12 &&
            !localStorage.length && !sessionStorage.length
    }""")
    await page.close()

    page = await visit(3)
    await check_form(page, True)
    await page.reload(wait_until="networkidle")
    await check_form(page, True)
    await submit(page, reuse=True)
    await page.fill("#username", "Other-host")
    await expect(page.locator("#password")).to_have_js_property("required", True)
    await expect(page.locator("#password")).to_have_value("")
    await page.evaluate("document.getElementById('join').requestSubmit()")
    assert await page.evaluate("active === null && window.offers === 1")
    assert calls == ["H", "L"] * 3
    await page.close()

    page = await visit(4)
    await check_form(page, True)
    other = await visit(5)
    await check_form(other, True)
    await page.click("#forget")
    await expect(page.locator("#forget")).to_be_hidden()
    await other.click("#go")
    await expect(other.locator("#status")).to_contain_text("重新输入")
    assert calls == ["H", "L"] * 3
    await other.close()
    await expect(page.locator("#password")).to_have_js_property("required", True)
    await page.reload(wait_until="networkidle")
    await check_form(page, False)
    await page.add_init_script(
        "Object.defineProperty(window, 'indexedDB', {value:null})"
    )
    await page.reload(wait_until="networkidle")
    await expect(page.locator("#remember")).to_be_disabled()
    await submit(page)
    assert not errors, errors
    print("PASS opt-in, negotiation failure, refresh, reuse, ID isolation and forget")


async def main():
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(
            channel="chrome",
            headless=True,
            args=[
                "--disable-background-networking",
                "--disable-sync",
                "--disable-extensions",
                "--no-proxy-server",
                "--host-resolver-rules=MAP * ~NOTFOUND",
            ],
        )
        try:
            context = await browser.new_context(
                service_workers="block",
                is_mobile=True,
                has_touch=True,
                viewport={"width": 390, "height": 820},
            )
            await check_remember(context)
        finally:
            await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
