"""Entry point for the Linux desktop application."""

import argparse
import asyncio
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
                # No video stack is needed to launch GTK or wait for a login.
                from desktop.peer import share

                key, sdp = accepted

                async def respond(answer):
                    wire = "S" + seal(key, "answer", sid, answer)
                    await asyncio.to_thread(signal.answer, offer, sid, wire)

                def connected():
                    status("已连接 · 对方可控制桌面")
                    return login.issue_ticket()

                status("正在建立连接")
                try:
                    await share(
                        device,
                        sdp,
                        offer.ice,
                        respond,
                        direct=settings.direct,
                        connected=connected,
                        revoke=login.revoke,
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
            except (URLError, OSError):
                status("网络连接中断，正在重试")
                await asyncio.sleep(2)
            except (InvalidTag, ValueError, KeyError, TypeError):
                status("请求无效，等待重新连接")
                await asyncio.sleep(0.5)
    finally:
        signal.close()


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
