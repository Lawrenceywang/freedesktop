"""Local only. Disposable pairing material, loopback video, simulated input."""
import asyncio
import runpy
import secrets
import tempfile
from pathlib import Path
from unittest.mock import Mock, patch
from PIL import Image
from playwright.async_api import async_playwright
from make_pair import build_pair
from host import Screen, Session, answer, new_peer
from pairing import seal, unseal, topic


async def test(folder):
    pin = f"{secrets.randbelow(1000000):06}"
    archive, local = build_pair(folder / 'private-pair', pin)
    key = runpy.run_path(str(archive))["private_pair_key"]()
    assert len(key) == 32
    assert runpy.run_path(str(archive))["private_pair_key"]() == key
    other, _ = build_pair(folder / "different", pin)
    assert runpy.run_path(str(other))["private_pair_key"]() != key
    site = "https://lawrenceywang.github.io/freedesktop/"
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(channel="chrome", headless=True,
                         args=["--disable-background-networking","--disable-sync","--disable-extensions"])
        try:
            for use_import in [False, True]:
                page = await browser.new_page()
                calls = []
                pc = new_peer(False)
                screen = Screen(lambda:Image.new("RGB",(640,360),"teal"), software=True)
                session = Session(Mock(),screen)
                ended = asyncio.Event()

                async def respond(url, body):
                    calls.append(1)
                    assert topic(key) + "h" in url
                    sid, sdp = unseal(key, "offer", body)
                    reply = await answer(pc, sdp, screen, session, ended)
                    return seal(key, "answer", sid, reply)

                try:
                    await page.expose_function("respond", respond)
                    await page.add_init_script("""
                      const Peer=window.RTCPeerConnection;
                      window.RTCPeerConnection=class extends Peer {
                        constructor(cfg){super({...cfg,iceServers:[]})}
                      };
                      let reply;
                      window.fetch=async(url,opts)=>{
                        if(opts.method==='POST'){
                          reply=await window.respond(url,opts.body);
                          return new Response('Sent successfully');
                        }
                        return new Response(reply);
                      }
                    """)
                    if use_import:
                        await page.route(site, lambda route:route.fulfill(
                            path=Path(__file__).with_name('freedesktop.html'),
                            content_type='text/html; charset=utf-8'))
                        await page.goto(site)
                        await page.set_input_files('#importPair',str(local))
                        await page.check('#keepPair',timeout=4000)
                    else:
                        await page.goto(local.resolve().as_uri())
                    assert '6 位 PIN' in await page.inner_text('#pinTitle')
                    await page.fill('#pin','123')
                    await page.click('#go')
                    assert '6 位数字' in await page.inner_text('#err')
                    await page.fill('#pin',f"{(int(pin)+1)%1000000:06}")
                    await page.wait_for_selector("#err:has-text('PIN 不正确')",timeout=5000)
                    assert not calls
                    await page.fill('#pin',pin)
                    await page.wait_for_function("document.querySelector('video').videoWidth===640",timeout=15000)
                    await page.wait_for_timeout(200)
                    assert len(calls)==1 and session.enabled
                    assert not await page.input_value('#pin')
                    assert not await page.is_visible('#options')
                    await page.click('#bye')
                    await page.reload()
                    assert '6 位 PIN' in await page.inner_text('#pinTitle')
                    assert not await page.input_value('#pin')
                    if use_import:
                        await page.click('#forgetDevice')
                        await page.reload()
                        assert '连接码' in await page.inner_text('#pinTitle')
                    print("PASS", "web import, remember, remove" if use_import else "local PIN entry")
                finally:
                    await page.close()
                    await pc.close()
                    screen.stop()
        finally:
            await browser.close()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        with patch("aioice.ice.get_host_addresses",return_value=["127.0.0.1"]):
            asyncio.run(test(Path(folder)))

