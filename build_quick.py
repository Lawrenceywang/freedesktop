"""Reproducible public builds. Only explicitly listed source files are packaged."""

from pathlib import Path
import zipfile

ROOT = Path(__file__).resolve().parent
HOST = (
    "host.py",
    "desktop/__init__.py",
    "desktop/access.py",
    "desktop/envelope.py",
    "desktop/signaling.py",
    "desktop/interfaces.py",
    "desktop/ice.py",
    "desktop/peer.py",
    "desktop/relay.py",
    "desktop/relay_video.py",
    "desktop/video.py",
    "desktop/viewer.py",
    "desktop/window.py",
    "desktop/session.py",
    "desktop/x11.py",
)
WEB = (
    "signal.js",
    "remember.js",
    "relay.js",
    "ice.js",
    "peer.js",
    "input.js",
    "stats.js",
    "health.js",
    "mirror.js",
    "app.js",
)


def page():
    def read(name):
        return (ROOT / "web" / name).read_text(encoding="utf-8").strip()

    scripts = "\n\n".join(read(name) for name in WEB)
    template = read("index.html")
    return (
        template.replace("/* CSS */", read("style.css")).replace("/* JS */", scripts)
        + "\n"
    )


def build(dest):
    with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name in ("quick.py", *HOST):
            data = (ROOT / name).read_bytes().replace(b"\r\n", b"\n")
            info = zipfile.ZipInfo("__main__.py" if name == "quick.py" else name)
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            archive.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED)


def build_server(dest):
    # Do not include local deployment settings or host credentials.
    files = (
        "docs/index.html",
        "server/broker.mjs",
        "README.md",
        "deploy/compose.yaml",
        "deploy/Caddyfile",
        "deploy/init.py",
    )
    with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name in files:
            archive.write(ROOT / name, name)


if __name__ == "__main__":
    public = page()
    for name in ("docs/index.html", "freedesktop.html"):
        (ROOT / name).write_text(public, encoding="utf-8", newline="\n")
    build(ROOT / "freedesktop-quick.pyz")
    (ROOT / "dist").mkdir(exist_ok=True)
    build(ROOT / "dist/freedesktop-quick.pyz")
    build_server(ROOT / "dist/freedesktop-server.zip")
