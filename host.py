"""Entry point for the Linux desktop application."""

import argparse
import asyncio
import base64
import os
from http.client import HTTPException
from pathlib import Path
import sys
from urllib.error import HTTPError, URLError

from cryptography.exceptions import InvalidTag

from desktop.access import Login
from desktop.envelope import seal
from desktop.signaling import Settings, Signaling


async def serve(device, profile, settings, status=print):
    login = Login(profile)
    signal = Signaling(settings, profile)
    try:
        while True:
            try:
                status("等待连接")
                offer = await asyncio.to_thread(signal.wait)
                if not offer:
                    continue
                sid, response, accepted = login.handle(offer.wire, offer.ice)
                if not accepted:
                    await asyncio.to_thread(signal.answer, offer, sid, response)
                    if response == "B":
                        status("尝试过于频繁，已暂停登录")
                        await asyncio.sleep(1)
                    continue
                key, request = accepted

                async def respond(answer):
                    wire = "S" + seal(key, "answer", sid, answer)
                    await asyncio.to_thread(signal.answer, offer, sid, wire)

                try:
                    await connect_viewer(
                        device, settings, request, offer.ice, respond, login, status
                    )
                finally:
                    login.disconnected()
            except HTTPError as exc:
                if exc.code == 403 and settings.site:
                    raise ValueError("服务器拒绝注册，请检查服务配置") from exc
                if exc.code == 409:
                    status("ID 已被占用，正在重试")
                else:
                    status(f"服务返回 HTTP {exc.code}，正在重试")
                await asyncio.sleep(3)
            except (HTTPException, URLError, OSError):
                status("网络连接中断，正在重试")
                await asyncio.sleep(2)
            except (InvalidTag, ValueError, KeyError, TypeError):
                status("请求无效，等待重新连接")
                await asyncio.sleep(0.5)
    finally:
        signal.close()


async def connect_viewer(device, settings, request, ice, respond, login, status):
    """Negotiate one transport. Never relay traffic for a private site or --direct."""
    from desktop.peer import share

    relay_only = isinstance(request, dict)
    features = set() if relay_only else set(request.splitlines())
    # A retry-capable public client needs a free mailbox for a fresh offer.
    # Don't start waiting for the relay handshake on the first attempt.
    first = not settings.site and "a=x-fd-retry:1" in features
    second = not settings.site and "a=x-fd-retry:2" in features
    allow = (
        not settings.direct
        and not settings.site
        and not first
        and (relay_only or "a=x-fd-https:1" in features)
    )
    secret = os.urandom(64) if allow else None
    if relay_only and not allow:
        await respond({"error": "direct-only"})
        return

    async def reply(sdp):
        if first:
            await respond({"sdp": sdp, "retry": True})
        elif sdp is None and secret is None:
            await respond({"error": "negotiation"})
        elif secret is None:
            # Preserve the v0.2.0 reply for older controllers and dedicated sites.
            await respond(sdp)
        else:
            await respond({"sdp": sdp, "relay": base64.b64encode(secret).decode()})

    def connected():
        status("已连接 · 对方可控制桌面")
        return login.issue_ticket()

    if relay_only:
        await reply(None)
    else:
        status("正在重试直连" if second else "正在建立连接")
        timeout = 8 if first or allow else 18
        if second and allow:
            timeout = 12
        used = await share(
            device,
            request,
            ice,
            reply,
            direct=settings.direct,
            connect_timeout=timeout,
            public=not settings.site,
            connected=connected,
            revoke=login.revoke,
        )
        if used or not allow:
            return

    from desktop.relay import run_relay

    def relayed():
        status("已连接 · 加密中继 ppng.io · 对方可控制桌面")
        return login.issue_ticket(wait_for_ack=True)

    status("正在连接加密中继 ppng.io")
    await run_relay(
        device,
        secret,
        viewer=request["viewer"] if relay_only else request,
        connected=relayed,
        confirm_ticket=login.confirm_ticket,
        revoke=login.revoke,
    )


def run_host(settings):
    from desktop.window import run

    run(settings, serve)


def main():
    parser = argparse.ArgumentParser(description="Linux 远程桌面")
    parser.add_argument("--config", type=Path, help="指定公网服务配置文件")
    parser.add_argument("--direct", action="store_true", help="仅允许 WebRTC 直连")
    args = parser.parse_args()
    try:
        run_host(Settings.load(args.config, args.direct))
    except (OSError, ValueError, RuntimeError) as exc:
        sys.exit(str(exc))


if __name__ == "__main__":
    main()
