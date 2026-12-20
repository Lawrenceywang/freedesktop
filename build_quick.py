"""Create a public zipapp, never include per-device data or local settings."""
from pathlib import Path
import zipfile

ROOT = Path(__file__).resolve().parent
FILES = ("quick.py", "host.py", "controls.py", "pairing.py", "screen.py", "make_pair.py", "freedesktop.html")


def build(dest):
    files = {name:(ROOT/name).read_bytes().replace(b"\r\n",b"\n") for name in FILES}
    if files['freedesktop.html'].count(b'<meta name="freedesktop-pair" content="">') != 1:
        raise ValueError("Public builds require the unbound controller template.")
    if any(b'content="FDP1.' in b for b in files.values()):
        raise ValueError("Do not publish private device files.")
    with zipfile.ZipFile(dest,"x") as archive:
        for name,data in files.items():
            info=zipfile.ZipInfo("__main__.py" if name=="quick.py" else name)
            info.create_system=3
            info.external_attr=0o100644<<16
            archive.writestr(info,data,compress_type=zipfile.ZIP_DEFLATED)


if __name__=="__main__":
    dest = ROOT / "dist"
    dest.mkdir(exist_ok=True)
    build(dest/"freedesktop-quick.pyz")

