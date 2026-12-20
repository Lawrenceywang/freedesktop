"""Isolated local-only interop test. Requires Playwright and Edge or Chrome."""
import asyncio
import base64
import os
from pathlib import Path
from unittest.mock import Mock, patch
from PIL import Image
from playwright.async_api import async_playwright
from host import Screen, Session, answer, new_peer
from pairing import seal, unseal, topic

async def main():
    key = os.urandom(32)
    pc = new_peer(False)
    screen = Screen(lambda:Image.new("RGB",(640,360),"teal"), software=True)
    device = Mock()
    session = Session(device, screen)
    ended = asyncio.Event()

    async def respond(url, body):
        assert topic(key)+"h?" in url
        sid, sdp = unseal(key,"offer",body)
        reply = await answer(pc,sdp,screen,session,ended)
        return seal(key,"answer",sid,reply)

    try:
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(channel=os.getenv("TEST_CHANNEL","chrome"),
                headless=True, args=["--disable-background-networking","--disable-sync",
                "--disable-extensions","--no-first-run","--disable-component-update"])
            page = await browser.new_page()
            page.on("pageerror", lambda err:print("page error",err))
            await page.expose_function("respond",respond)
            await page.add_init_script("""
              const Peer=window.RTCPeerConnection;
              window.RTCPeerConnection=class extends Peer {
                constructor(cfg){super({...cfg,iceServers:[]})}
              };
              let push;
              window.fetch=async(url,opts)=>{
                if(url.endsWith('c/json')){
                  return new Response(new ReadableStream({start(c){
                    push=obj=>c.enqueue(new TextEncoder().encode(JSON.stringify(obj)+'\\n'));
                    push({event:'open'});
                  }}));
                }
                const body=await window.respond(url,opts.body);
                push({event:'message',message:body});
                return new Response('ok');
              }
            """)
            await page.goto(Path(__file__).with_name("freedesktop.html").resolve().as_uri())
            await page.fill("#pin",base64.urlsafe_b64encode(key).decode().rstrip("="))
            await page.click("#go")
            try:
                await page.wait_for_function("document.querySelector('video').videoWidth===640",timeout=18000)
                assert not session.enabled
                await page.click("#toggle")
                await page.click("#screen")
                await page.keyboard.press("e")
                await page.wait_for_timeout(1800)
                assert session.enabled
                assert any(call.args[0][0]=="mouse" for call in device.apply.call_args_list)
                assert any(call.args[0][0]=="key" for call in device.apply.call_args_list)
                print("PASS",await page.inner_text("header"))
                await page.click("#bye")
                await page.wait_for_selector("#gate")
            except Exception:
                print("status",await page.inner_text("#err"))
                raise
            finally:
                await browser.close()
    finally:
        await pc.close()
        screen.stop()

if __name__ == "__main__":
    with patch("aioice.ice.get_host_addresses",return_value=["127.0.0.1"]):
        asyncio.run(main())
