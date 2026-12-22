"""Generate server secrets and the matching host settings, never a desktop PIN."""

import ipaddress
import json
from pathlib import Path
import re
import secrets
import argparse
import os


def initialize(folder, domain, public_ip, local_ip=None):
    if not re.fullmatch(r"[a-zA-Z0-9.-]+", domain):
        raise ValueError("请使用域名，不含协议、端口或路径")
    public = ipaddress.IPv4Address(public_ip)
    local = ipaddress.IPv4Address(local_ip or public_ip)
    env, client = folder / ".env", folder / "host.local.json"
    if env.exists() or client.exists():
        raise FileExistsError("已有部署配置，未覆盖。")
    token = secrets.token_hex(32)
    with env.open("x") as out:
        out.write(f"DOMAIN={domain}\nPUBLIC_IP={public}\nLOCAL_IP={local}\n")
        out.write(f"FD_HOST_TOKEN={token}\nFD_TURN_SECRET={secrets.token_hex(32)}\n")
    with client.open("x") as out:
        json.dump({"site": f"https://{domain}", "token": token}, out, indent=2)
    print("已创建 .env 和 host.local.json。仅将 host.local.json 保存在被控 Linux 上。")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="为专用信令与 TURN 服务生成配置")
    parser.add_argument("domain")
    parser.add_argument("public_ip")
    parser.add_argument("--local-ip", help="云主机网卡实际地址，默认使用公网地址")
    args = parser.parse_args()
    os.umask(0o077)
    initialize(
        Path(__file__).resolve().parent, args.domain, args.public_ip, args.local_ip
    )
