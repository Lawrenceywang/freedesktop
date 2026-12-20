"""freedesktop 0.1.2 preview • Ubuntu Xorg host, no service or auto-start."""
import sys
from pathlib import Path
BASE = Path(__file__).resolve().parent
PAIR_ARCHIVE = BASE if BASE.suffix == ".pyz" else None
if BASE.suffix == ".pyz":
    BASE = BASE.parent
    sys.path.insert(0, str(BASE/"lib"))
else:
    sys.path[:0] = [str(BASE), str(BASE/"lib")]

import asyncio
import json
import re
import hashlib
import queue
import struct
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import base64
import os
import threading
import time
import urllib.request
import socket
from aiortc import (RTCPeerConnection, RTCConfiguration, RTCBundlePolicy,
                    RTCIceServer, RTCSessionDescription, RTCRtpSender)
from controls import XInput, Session
from pairing import STUN, RETRY_STUN, seal, unseal, topic, validate
from screen import Screen


def new_peer(online=True, *, stun=STUN):
    servers = [RTCIceServer(urls=stun)] if online else []
    return RTCPeerConnection(RTCConfiguration(iceServers=servers,
                             bundlePolicy=RTCBundlePolicy.MAX_BUNDLE))


async def answer(pc, sdp, screen, session, ended, *, allow_turn=False):
    validate(sdp, allow_turn=allow_turn)
    # An mDNS-only offer often cannot resolve across routed networks. Let
    # ICE learn the authenticated browser endpoint via inbound checks.
    lines = [line for line in sdp.splitlines() if line.startswith("a=candidate:")]
    if lines and all(".local " in line for line in lines):
        sdp = sdp.replace("a=end-of-candidates\r\n", "")
    via_turn = bool(re.search(r"\btyp\s+relay\b", sdp, re.I))
    @pc.on("connectionstatechange")
    def state():
        if pc.connectionState in ("failed", "closed", "disconnected"):
            ended.set()

    @pc.on("datachannel")
    def on_channel(channel):
        if ended.is_set() or channel.label != "controls":
            channel.close()
            return
        session.connected = True
        print("WebRTC（可用 TURN）" if via_turn else "已直连", "· 桌面共享中 · Ctrl+C 停止", flush=True)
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


PIPE = "https://ppng.io/"

def post(destination, data):
    req = urllib.request.Request(PIPE + destination, data.encode("ascii"),
        headers={"Content-Type": "text/plain", "Cache-Control": "no-store"})
    with urllib.request.urlopen(req, timeout=18) as response:
        status = response.read(4096)
        if b"Sent successfully" not in status:
            raise RuntimeError("answer not delivered")


def take(destination):
    req = urllib.request.Request(PIPE + destination, headers={"Cache-Control":"no-store"})
    with urllib.request.urlopen(req, timeout=65) as stream:
        return stream.read(4001).decode("ascii")


def subscribe(destination, loop, receive):
    # A single, short encrypted offer per GET. Never send a desktop frame here.
    while not loop.is_closed():
        try:
            msg = take(destination)
            if not loop.is_closed():
                loop.call_soon_threadsafe(receive, msg)
        except (socket.timeout, TimeoutError):
            continue
        except Exception as err:
            print("配对通道重连中 · ppng.io", type(err).__name__,
                  getattr(err, "code", ""), flush=True)
            time.sleep(4)


# Streaming fallback. Each attempt receives two independent, single-use
# keys over the authenticated pairing channel. No long-term key in a URL.
def stream_path(k):
    return PIPE + "fdr-" + hashlib.sha256(k).hexdigest()


def frame(cipher, seq, payload, label):
    encrypted = cipher.encrypt(seq.to_bytes(12,"big"), payload, label)
    return struct.pack(">I",len(encrypted)) + encrypted


def read_frame(stream, cipher, seq, label, limit=1024):
    header = stream.read(4)
    if len(header) != 4:
        raise EOFError()
    length, = struct.unpack(">I",header)
    if not 16 <= length <= limit:
        raise ValueError("invalid frame length")
    encrypted = stream.read(length)
    if len(encrypted) != length:
        raise EOFError()
    return cipher.decrypt(seq.to_bytes(12,"big"), encrypted, label)


async def run_relay(device, keys, source=None):
    loop = asyncio.get_running_loop()
    stop = threading.Event()
    outgoing = queue.Queue(maxsize=2)
    incoming = asyncio.Queue(maxsize=256)
    wake = asyncio.Event()
    capture = wake_task = None
    screen = source or Screen()
    screen.mode = 0
    session = Session(device, screen)
    ck, vk = keys[:32], keys[32:]
    video = AESGCM(vk)

    def deliver(msg):
        if not stop.is_set():
            if incoming.full():
                stop.set()
            else:
                incoming.put_nowait(msg)
                wake.set()

    def read_controls():
        cipher = AESGCM(ck)
        try:
            for attempt in range(3):
                if stop.is_set():
                    return
                try:
                    response = urllib.request.urlopen(stream_path(ck),timeout=18)
                    break
                except OSError:
                    if attempt == 2:
                        raise
                    stop.wait(0.6)
            with response:
                seq = 0
                while not stop.is_set():
                    data = read_frame(response,cipher,seq,b"controls")
                    seq += 1
                    loop.call_soon_threadsafe(deliver,data.decode("utf-8"))
        except Exception as e:
            if not stop.is_set():
                print("中继控制通道关闭",type(e).__name__,flush=True)
        finally:
            stop.set()

    def chunks():
        while not stop.is_set():
            try:
                yield outgoing.get(timeout=.3)
            except queue.Empty:
                continue

    def write_video():
        req = urllib.request.Request(stream_path(vk),data=chunks(),method="POST",
            headers={"Content-Type":"application/octet-stream","Cache-Control":"no-store"})
        try:
            with urllib.request.urlopen(req,timeout=20) as response:
                response.read(4096)
        except Exception as e:
            if not stop.is_set():
                print("中继画面通道关闭",type(e).__name__,flush=True)
        finally:
            stop.set()

    try:
        threading.Thread(target=read_controls,daemon=True).start()
        first = await asyncio.wait_for(incoming.get(),18)
        if first != '["hello",2]':
            raise ValueError("invalid relay handshake")
        print("加密中继已连接 · 默认仅观看 · Ctrl+C 停止",flush=True)
        threading.Thread(target=write_video,daemon=True).start()
        seq, ack, ping = 0, -1, 0
        outstanding = {}
        limit = 6
        last_ack = last_ping = time.monotonic()
        while not stop.is_set():
            while not incoming.empty():
                msg = incoming.get_nowait()
                data = json.loads(msg)
                if not isinstance(data,list) or not data:
                    continue
                if data[0]=="bye":
                    return
                if data[0]=="ack":
                    if type(data[1]) is int and ack < data[1] < seq:
                        ack = data[1]
                        last_ack = time.monotonic()
                        # Bound both queued bytes and the number of frames in flight.
                        rtt = last_ack - outstanding[ack][0]
                        limit = min(16,max(4,int(20*rtt)+1))
                        outstanding = {i:item for i,item in outstanding.items() if i>ack}
                    continue
                if data[0]=="ping":
                    ping = int(data[1])
                    last_ping = time.monotonic()
                    continue
                # Require proof the viewer can receive and decode authenticated video.
                if ack >= 0:
                    session.consume(msg)
            if time.monotonic()-min(last_ping,last_ack) > (14 if ack<0 else 8):
                print("中继心跳超时，已停止共享",flush=True)
                break
            if outgoing.full() or seq-ack > limit or sum(n for _,n in outstanding.values())>240000:
                await asyncio.sleep(.012)
                continue
            # Handle controls as soon as they arrive while the next
            # screenshot is being captured. Never queue a second capture.
            if capture is None:
                capture = asyncio.create_task(screen.recv())
            if not capture.done():
                wake.clear()
                wake_task = asyncio.create_task(wake.wait())
                await asyncio.wait({capture, wake_task}, timeout=.2,
                                   return_when=asyncio.FIRST_COMPLETED)
                wake_task.cancel()
                continue
            packet = capture.result()
            capture = None
            if stop.is_set():
                break
            meta = json.dumps([ping,screen.name,screen.cost,packet.is_keyframe]).encode()
            payload = struct.pack(">H",len(meta))+meta+bytes(packet)
            outgoing.put_nowait(frame(video,seq,payload,b"video"))
            outstanding[seq] = (time.monotonic(),len(payload))
            seq += 1
            ping = 0
    finally:
        stop.set()
        for task in (capture, wake_task):
            if task:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        session.stop()
        screen.stop()


# Only a fresh, authenticated follow-up for the outstanding session may
# introduce a configured browser TURN candidate. No TURN password is sent.
RETRY = "a=x-fd-retry:1\r\n"
FALLBACK = "a=x-fd-fallback:2\r\n"


async def serve(device, key, allow_relay=False):
    seen = {}
    inbox = asyncio.Queue(maxsize=1)
    followup = asyncio.Queue(maxsize=1)
    busy = False
    expected = None

    def receive(msg):
        try:
            sid, sdp = unseal(key, "offer", msg, allow_turn=bool(expected and allow_relay))
            target = inbox
            if busy:
                if not expected or not sdp.endswith(expected):
                    return
                sdp = sdp.removesuffix(expected)
                target = followup
            elif "a=x-fd-repeat:" in sdp:
                return
        except Exception:
            return
        now = time.monotonic()
        for old in list(seen):
            if now - seen[old] > 200:
                del seen[old]
        if sid not in seen and not target.full():
            seen[sid] = now
            target.put_nowait((sid, sdp))

    threading.Thread(target=subscribe, daemon=True,
                     args=(topic(key)+"h", asyncio.get_running_loop(), receive)).start()
    while True:
        sid, sdp = await inbox.get()
        busy = True
        requested = sdp.endswith(FALLBACK)
        sdp = sdp.removesuffix(FALLBACK)
        retry = sdp.endswith(RETRY)
        sdp = sdp.removesuffix(RETRY)
        keys = os.urandom(64) if requested and allow_relay else None
        try:
            for n in range(2 if retry else 1):
                if retry and n == 0:
                    expected = "a=x-fd-repeat:" + sid + "\r\n"
                else:
                    expected = None
                can_turn = n == 1 and keys is not None
                pc = new_peer(stun=RETRY_STUN if n else STUN)
                screen, ended = Screen(), asyncio.Event()
                session = Session(device, screen)
                session.connected = False
                try:
                    print("换用新端口重试…" if n else "收到已验证的请求，尝试直连…", flush=True)
                    reply = await asyncio.wait_for(
                        answer(pc, sdp, screen, session, ended, allow_turn=can_turn), 18)
                    print("本机 ICE 候选 · 公网映射", reply.count(" typ srflx"),
                          "· 本地", reply.count(" typ host"), flush=True)
                    if expected:
                        reply += RETRY
                    if keys:
                        reply += "a=x-fd-session:"+base64.b64encode(keys).decode()+"\r\n"
                    await asyncio.to_thread(post, "fd-reply-"+sid, seal(key, "answer", sid, reply))
                    start = session.last = time.monotonic()
                    while True:
                        if session.connected:
                            expected = None
                            if ended.is_set() or screen.readyState == "ended":
                                break
                            if time.monotonic() - session.last > 14:
                                print("心跳超时，已停止共享", flush=True)
                                break
                        elif expected:
                            # Wait even if this ICE agent failed early. The viewer
                            # must explicitly request the second pair of sockets.
                            if not followup.empty() or time.monotonic() - start > 23:
                                break
                        elif ended.is_set() or time.monotonic() - start > (7 if keys else 21):
                            break
                        await asyncio.sleep(.1)
                finally:
                    ended.set()
                    session.stop()
                    await pc.close()
                    screen.stop()
                if session.connected:
                    break
                if expected and not followup.empty():
                    sid, sdp = followup.get_nowait()
                    continue
                expected = None
                if keys:
                    print("WebRTC 未建立 · 等待应急中继", flush=True)
                    await run_relay(device, keys)
                break
        except Exception as err:
            print("会话未建立或通道已关闭", type(err).__name__, flush=True)
        finally:
            expected = None
            if not followup.empty():
                followup.get_nowait()
            busy = False
            print("会话已结束 · 等待重新连接", flush=True)


def private_pair_key():
    if PAIR_ARCHIVE is None:
        return None
    import zipfile
    with zipfile.ZipFile(PAIR_ARCHIVE) as archive:
        if "device.key" not in archive.namelist():
            return None
        key = archive.read("device.key")
    if len(key) != 32:
        raise ValueError("配对文件已损坏")
    return key


if __name__ == "__main__":
    if not os.getenv("DISPLAY") or os.getenv("XDG_SESSION_TYPE", "x11") != "x11":
        sys.exit("请登录 Ubuntu on Xorg 后在桌面终端启动。此版不支持 Wayland。")
    print("freedesktop 0.1.2 预览版  |  Ubuntu → Windows  |  优先直连")
    paired = private_pair_key()
    if paired:
        print("固定配对 · 共享当前桌面。只在你授权的电脑上运行。")
        print("专属文件含设备密钥，请勿转发或上传。按 Ctrl+C 停止本次共享。")
        print("再次运行此文件会恢复同一配对。撤销旧配对请停止并更换整对文件。")
    else:
        print("共享整个已登录的桌面。持连接码者可观看并操作，直至本程序退出。")
    print("使用 ppng.io 传送加密的配对信息，使用 Cloudflare 和 Google STUN 探测地址。")
    print("第三方可见网络地址和时间。请确认你有权共享此电脑并使用这些服务。")
    print("选择 YES 后，若直连失败且网页允许中继，可经控制端指定的 TURN 或 ppng.io 转发加密画面和键鼠。")
    print("服务商可见 IP、时间和流量，可能产生网络流量费用。请确认公司允许使用该服务。")
    choice = input("YES 允许备用中继，DIRECT 仅直连，其他输入退出 > ").strip().upper()
    if choice not in ("YES","DIRECT"):
        sys.exit(0)
    device = XInput()
    key = paired or os.urandom(32)
    if paired:
        print("请在 Windows 打开配套的 freedesktop-windows.html，输入 6 位 PIN。")
        print("等待连接 · 保持本窗口打开 · Ctrl+C 停止共享", flush=True)
    else:
        print("仅在自己的 Windows 端输入连接码，勿截图或发给他人。")
        print("FD1-"+base64.urlsafe_b64encode(key).decode().rstrip("="))
        print("等待网页连接，保持本窗口打开。按 Ctrl+C 撤销连接码并停止。", flush=True)
    try:
        asyncio.run(serve(device, key, choice=="YES"))
    except KeyboardInterrupt:
        print("共享已关闭。")
    finally:
        device.release()
        device.d.close()
