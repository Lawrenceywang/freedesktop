"""From source dir: python build.py <linux_wheels_dir> <output_dir>"""
import hashlib
import io
from pathlib import Path, PurePosixPath
import sys
import tarfile
import zipfile

src = Path(__file__).resolve().parent
wheels, out = map(Path, sys.argv[1:3])
out.mkdir(exist_ok=True)
manifest = (src/"wheels.sha256").read_text().splitlines()
name = "freedesktop-0.1.2-ubuntu22.04-x86_64.tar.gz"
with tarfile.open(out/name, "w:gz", compresslevel=4) as dest:
    files = set()
    def add(path, data, mode=0o644):
        assert ".." not in PurePosixPath(path).parts and not path.startswith("/")
        assert path not in files, path
        files.add(path)
        info = tarfile.TarInfo("freedesktop/"+path)
        info.mode, info.size = mode, len(data)
        dest.addfile(info, io.BytesIO(data))

    for file in ("host.py", "screen.py", "controls.py", "pairing.py", "README.md",
                 "wheels.sha256", "freedesktop", "test_direct.py"):
        add(file, (src/file).read_bytes().replace(b"\r\n", b"\n"), 0o755 if file=="freedesktop" else 0o644)
    for line in manifest:
        digest, file = line.split()
        data = (wheels/file).read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError("hash mismatch "+file)
        with zipfile.ZipFile(io.BytesIO(data)) as wheel:
            for n in wheel.namelist():
                if not n.endswith("/"):
                    add("lib/"+n, wheel.read(n), 0o755 if ".so" in n else 0o644)
with tarfile.open(out/name) as arc:
    assert arc.getmember("freedesktop/freedesktop").mode == 0o755
    assert not any(".data/purelib" in n or ".data/platlib" in n for n in arc.getnames())
    assert any("libavcodec" in n for n in arc.getnames())
print("Ubuntu archive verified", len(files), "files")
with zipfile.ZipFile(out/"freedesktop-update.pyz", "w", zipfile.ZIP_DEFLATED) as patch:
    # Isolated Python keeps the zipapp ahead of the old installation.
    # Reuse only its existing binary dependencies.
    patch.write(src/"host.py", "__main__.py")
    for file in ("screen.py", "controls.py", "pairing.py"):
        patch.write(src/file, file)
with zipfile.ZipFile(out/"freedesktop-0.1.2-source.zip","w",zipfile.ZIP_DEFLATED) as bundle:
    for file in src.iterdir():
        if file.name in {"host.py", "screen.py", "controls.py", "pairing.py", "README.md",
                         "wheels.sha256", "freedesktop", "test_direct.py", "test_browser.py",
                         "requirements.txt", "freedesktop.html", "Launcher.cs", "build.py",
                         ".gitignore", "make_pair.py", "test_pair.py"} and file.is_file():
            if file.name=="freedesktop.html" and 'content="FDP1.' in file.read_text(encoding="utf-8"):
                raise ValueError("Do not publish a personal client.")
            bundle.write(file, "freedesktop/"+file.name)
