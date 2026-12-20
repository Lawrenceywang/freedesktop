"""freedesktop 0.1.0 preview • Ubuntu Xorg host, no service or auto-start."""
import sys
from pathlib import Path
BASE = Path(__file__).resolve().parent
sys.path[:0] = [str(BASE), str(BASE/"lib")]

import asyncio
import base64
import json
import os
import threading
import time
import urllib.request
from aiortc import (RTCPeerConnection, RTCConfiguration, RTCBundlePolicy,
                    RTCIceServer, RTCSessionDescription, RTCRtpSender)
from controls import XInput, Session
from pairing import STUN, BROKER, seal, unseal, topic, validate
from screen import Screen


def new_peer(online=True):
    servers = [RTCIceServer(urls=STUN)] if online else []
    return RTCPeerConnection(RTCConfiguration(iceServers=servers,
                             bundlePolicy=RTCBundlePolicy.MAX_BUNDLE))


async def answer(pc, sdp, screen, session, ended):
    validate(sdp)
    @pc.on("connectionstatechange")
    def state():
        if pc.connectionState in ("failed", "closed", "disconnected"):
            ended.set()

    @pc.on("datachannel")
    def on_channel(channel):
        if channel.label != "controls":
            channel.close()
            return
        print("已直连 · 桌面共享中 · Ctrl+C 停止", flush=True)
        session.last = time.monotonic()
        @channel.on("close")
        def closed():
            ended.set()
        @channel.on("message")
        def receive(msg):
            if not ended.is_set():
                response = session.consume(msg)
                if response and channel.readyState == "open":
                    channel.send(response)

    sender = pc.addTrack(screen)
    transceiver = next(t for t in pc.getTransceivers() if t.sender == sender)
    transceiver.setCodecPreferences([c for c in RTCRtpSender.getCapabilities("video").codecs
                                     if c.mimeType.lower() == "video/h264"])
    await pc.setRemoteDescription(RTCSessionDescription(sdp=sdp, type="offer"))
    await pc.setLocalDescription(await pc.createAnswer())
    reply = pc.localDescription.sdp
    validate(reply)
    return reply


def post(destination, data):
    req = urllib.request.Request(BROKER + destination, data.encode(),
        headers={"X-Cache": "no", "X-Firebase": "no", "Content-Type": "text/plain"})
    for attempt in range(2):
        try:
            with urllib.request.urlopen(req, timeout=9) as response:
                response.read(8192)
                return
        except OSError:
            if attempt:
                raise
            time.sleep(1)


def subscribe(destination, loop, receive):
    while not loop.is_closed():
        try:
            with urllib.request.urlopen(BROKER + destination + "/json", timeout=80) as stream:
                while not loop.is_closed():
                    line = stream.readline(16384)
                    if not line:
                        break
                    event = json.loads(line)
                    if event.get("event") == "open":
                        print("配对服务在线 · 等待 Windows 连接", flush=True)
                    elif event.get("event") == "message":
                        loop.call_soon_threadsafe(receive, event.get("message"))
        except Exception as err:
            print("配对服务暂不可用，10 秒后重试", type(err).__name__, flush=True)
        time.sleep(10)


async def serve(device, key):
    seen = {}
    inbox = asyncio.Queue(maxsize=1)
    busy = False
    def receive(msg):
        if busy or inbox.full():
            return
        try:
            sid, sdp = unseal(key, "offer", msg)
        except Exception:
            return
        now = time.monotonic()
        for old in list(seen):
            if now - seen[old] > 200:
                del seen[old]
        if sid not in seen:
            seen[sid] = now
            inbox.put_nowait((sid, sdp))

    threading.Thread(target=subscribe, daemon=True,
                     args=(topic(key)+"h", asyncio.get_running_loop(), receive)).start()
    while True:
        sid, sdp = await inbox.get()
        busy = True
        pc, screen, ended = new_peer(), Screen(), asyncio.Event()
        session = Session(device, screen)
        try:
            print("收到已验证的请求，尝试直连…", flush=True)
            reply = await asyncio.wait_for(answer(pc, sdp, screen, session, ended), 18)
            print("本机 ICE 候选 · 公网映射", reply.count(" typ srflx"),
                  "· 本地", reply.count(" typ host"), flush=True)
            await asyncio.to_thread(post, topic(key)+"c", seal(key, "answer", sid, reply))
            session.last = time.monotonic()
            while not ended.is_set():
                if time.monotonic()-session.last > 25 or screen.readyState == "ended":
                    print("直连或心跳超时，已停止共享", flush=True)
                    break
                await asyncio.sleep(0.25)
        except Exception as err:
            print("直连失败，未使用中继", type(err).__name__, flush=True)
        finally:
            ended.set()
            session.stop()
            await pc.close()
            screen.stop()
            busy = False
            print("会话已结束 · 等待重新连接", flush=True)


if __name__ == "__main__":
    if not os.getenv("DISPLAY") or os.getenv("XDG_SESSION_TYPE", "x11") != "x11":
        sys.exit("请登录 Ubuntu on Xorg 后在桌面终端启动。此版不支持 Wayland。")
    print("freedesktop 0.1.0 预览版  |  Ubuntu → Windows  |  仅直连")
    print("共享整个已登录的桌面。持连接码者可观看并操作，直至本程序退出。")
    print("使用 ntfy.sh 传送加密的配对信息，使用 Cloudflare STUN 探测地址。")
    print("第三方可见网络地址和时间。请确认你有权共享此电脑并使用这些服务。")
    if input("输入 YES 启用，其他输入退出 > ").strip() != "YES":
        sys.exit(0)
    device = XInput()
    key = os.urandom(32)
    print("仅在自己的 Windows 端输入连接码，勿截图或发给他人。")
    print(base64.urlsafe_b64encode(key).decode().rstrip("="))
    print("保持本窗口打开。按 Ctrl+C 撤销连接码并停止。", flush=True)
    try:
        asyncio.run(serve(device, key))
    except KeyboardInterrupt:
        print("共享已关闭。")
    finally:
        device.release()
        device.d.close()
