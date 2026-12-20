"""Build two private, matching files. Never put either in a release or a repo."""
import base64
import getpass
import hashlib
import os
from pathlib import Path
import re
import zipfile

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

SRC = Path(__file__).resolve().parent
MARKER = '<meta name="freedesktop-pair" content="">'
AAD = b"freedesktop/pair/v1"


def build_pair(location, pin):
    if not re.fullmatch(r"[0-9]{6}", pin):
        raise ValueError("请输入 6 位数字。")
    def resource(name):
        if SRC.suffix == ".pyz":
            with zipfile.ZipFile(SRC) as bundle:
                return bundle.read(name)
        return (SRC / name).read_bytes()
    template = resource("freedesktop.html").decode("utf-8")
    if template.count(MARKER) != 1:
        raise ValueError("请使用未绑定的控制端源文件。")
    location = Path(location)
    location.mkdir(mode=0o700, parents=True, exist_ok=False)
    host = location / "freedesktop-ubuntu.pyz"
    client = location / "freedesktop-windows.html"
    key = os.urandom(32)
    salt, nonce = os.urandom(16), os.urandom(12)
    wrap = hashlib.pbkdf2_hmac("sha256", pin.encode("ascii"), salt, 600000, 32)
    protected = AESGCM(wrap).encrypt(nonce, key, AAD)
    profile = "FDP1." + base64.b64encode(salt + nonce + protected).decode("ascii")
    with zipfile.ZipFile(host, "x", zipfile.ZIP_DEFLATED) as arc:
        arc.writestr("__main__.py", resource("host.py"))
        for name in ("screen.py", "controls.py", "pairing.py"):
            arc.writestr(name, resource(name))
        arc.writestr("device.key", key)
    host.chmod(0o600)
    client.write_text(template.replace(MARKER, MARKER.replace('""', '"'+profile+'"')), encoding="utf-8")
    client.chmod(0o600)
    return host, client


if __name__ == "__main__":
    print("生成一对专属文件。请勿将任一文件上传、分享或提交到代码仓库。")
    pin = getpass.getpass("为 Windows 控制端设置固定 6 位数字 PIN > ")
    if getpass.getpass("请再输入一次 > ") != pin:
        raise SystemExit("两次输入不同。")
    import sys
    destination = Path(sys.argv[1]) if len(sys.argv) > 1 else Path.home() / "private-pair"
    if destination.exists():
        raise SystemExit("输出目录已存在。请使用新的目录以免覆盖原配对。")
    build_pair(destination, pin)
    print("已生成专属文件，请妥善保管。", destination)

