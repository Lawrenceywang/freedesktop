"""Isolated local-only interop test. Add FD_PIPE_TEST=1 for real encrypted signaling using a random key."""
import asyncio
import base64
import os
from pathlib import Path
from unittest.mock import Mock, patch
from PIL import Image
from playwright.async_api import async_playwright
from host import Screen, Session, answer, new_peer, take, post
from pairing import seal, unseal, topic

async def main():
    key = os.urandom(32)
    pc = new_peer(False)
    screen = Screen(lambda:Image.new("RGB",(640,360),"teal"), software=True)
    device = Mock()
    session = Session(device, screen)
    ended = asyncio.Event()

    async def respond(url, body):
        assert topic(key)+"h" in url
        sid, sdp = unseal(key,"offer",body)
        reply = await answer(pc,sdp,screen,session,ended)
        return seal(key,"answer",sid,reply)

    import host
    force_relay = os.getenv("FD_RELAY_TEST") == "1"
    retry_direct = os.getenv("FD_RETRY_TEST") == "1"
    runner = None
    if force_relay or retry_direct:
        if os.getenv("FD_PIPE_TEST") != "1":
            raise RuntimeError("Relay smoke test requires FD_PIPE_TEST=1")
        # Synthetic source and input only. Hold back the direct answer at the
        # browser so the real auto-fallback timer runs.
        host.Screen = lambda: Screen(lambda:Image.new("RGB",(640,360),"teal"),software=True)
        runner=asyncio.create_task(host.serve(device,key,allow_relay=force_relay))
    try:
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(channel=os.getenv("TEST_CHANNEL","chrome"),
                headless=True, args=["--disable-background-networking","--disable-sync",
                "--disable-extensions","--no-first-run","--disable-component-update"])
            page = await browser.new_page()
            page.on("pageerror", lambda err:print("page error",err))
            await page.expose_function("respond",respond)
            use_pipe = os.getenv("FD_PIPE_TEST") == "1"
            async def real_reply():
                msg = await asyncio.to_thread(take, topic(key)+"h")
                body = await respond(topic(key)+"h",msg)
                sid, _ = unseal(key,"offer",msg)
                await asyncio.to_thread(post,"fd-reply-"+sid,body)
            task = asyncio.create_task(real_reply()) if use_pipe and not runner else None
            await page.add_init_script("""
              const Peer=window.RTCPeerConnection;
              window.RTCPeerConnection=class extends Peer {
                constructor(cfg){super({...cfg,iceServers:[]})}
              };
            """)
            if force_relay:
                await page.add_init_script("""
                  RTCPeerConnection.prototype.setRemoteDescription=async()=>{};
                """)
            elif retry_direct:
                await page.add_init_script("""
                  const original=RTCPeerConnection.prototype.setRemoteDescription;
                  let calls=0;
                  RTCPeerConnection.prototype.setRemoteDescription=async function(d){
                    if(++calls===1)return;
                    return original.call(this,d);
                  };
                """)
            if not use_pipe:
                await page.add_init_script("""
                  let reply;
                  window.fetch=async(url,opts)=>{
                    if(opts.method==="POST"){
                      reply=await window.respond(url,opts.body);
                      return new Response('[INFO] Sent successfully!');
                    }
                    return new Response(reply);
                  }
                """)
            site="https://lawrenceywang.github.io/freedesktop/"
            await page.route(site,lambda r:r.fulfill(path=Path(__file__).with_name("freedesktop.html"),
                                                   content_type="text/html; charset=utf-8"))
            await page.goto(site)
            await page.evaluate("""() => {
                window.testPaste = text => {
                    const data = new DataTransfer();
                    data.setData('text/plain', text);
                    document.getElementById('pin').dispatchEvent(
                        new ClipboardEvent('paste',{clipboardData:data,cancelable:true,bubbles:true}));
                };
                window.pairRequests = 0;
                const fetchBefore = window.fetch;
                window.fetch = (...args) => { window.pairRequests++; return fetchBefore(...args) };
            }""")
            await page.fill("#pin","A"*43)
            await page.click("#go")
            await page.wait_for_selector("#err:has-text('旧版连接码')",timeout=3500)
            code="FD1-"+base64.urlsafe_b64encode(key).decode().rstrip("=")
            for bad,tip in [(code[:43],"还差 4 位"),(code[:46],"还差 1 位"),
                            (code+"-","多了 1 位"),(code[:-1]+"!","无效字符"),
                            (code+code,"多了 47 位")]:
                await page.evaluate("value=>testPaste(value)",bad)
                await page.click("#go")
                assert tip in await page.inner_text("#err")
                assert len(await page.input_value("#pin"))==len(bad)
                assert await page.evaluate("window.pairRequests") == 0
            await page.evaluate("value=>testPaste(value)", "  "+code[:18]+"\r\n\u200b "+code[18:]+"\u00a0")
            assert "格式正确" in await page.inner_text("#codeCount")
            assert await page.inner_text("#err")==""
            await page.click("#go")
            assert not await page.input_value("#pin")
            try:
                await page.wait_for_function("document.querySelector('video').videoWidth===640",timeout=43000 if use_pipe else 18000)
                if task:
                    await asyncio.wait_for(task,5)
                assert not session.enabled
                await page.click("#toggle")
                await page.click("#screen")
                await page.keyboard.press("e")
                await page.wait_for_timeout(1800)
                if force_relay:
                    assert "加密中继" in await page.inner_text("#route")
                else:
                    assert retry_direct or session.enabled
                    assert "直连" in await page.inner_text("#route")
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
        if runner:
            runner.cancel()
            await asyncio.gather(runner,return_exceptions=True)
        await pc.close()
        screen.stop()

if __name__ == "__main__":
    with patch("aioice.ice.get_host_addresses",return_value=["127.0.0.1"]):
        asyncio.run(main())
