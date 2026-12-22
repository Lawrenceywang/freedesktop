"""Build a self-contained Ubuntu 22.04 x86_64 archive from pinned wheels."""

import hashlib
import io
from pathlib import Path, PurePosixPath
import sys
import tarfile
import zipfile

from build_quick import HOST, ROOT, page


def build(wheels, out):
    out.mkdir(exist_ok=True)
    files = set()
    with tarfile.open(
        out / "freedesktop-0.2.0-ubuntu22.04-x86_64.tar.gz", "w:gz", compresslevel=4
    ) as dest:

        def add(path, data, mode=0o644):
            if (
                ".." in PurePosixPath(path).parts
                or path.startswith("/")
                or path in files
            ):
                raise ValueError(path)
            files.add(path)
            info = tarfile.TarInfo("freedesktop/" + path)
            info.mode, info.size = mode, len(data)
            dest.addfile(info, io.BytesIO(data))

        for file in (*HOST, "README.md", "wheels.sha256"):
            add(file, (ROOT / file).read_bytes().replace(b"\r\n", b"\n"))
        add("freedesktop.html", page().encode())
        add(
            "freedesktop",
            b'#!/bin/sh\nset -eu\ncd "$(dirname "$0")"\n'
            b'exec /usr/bin/python3.10 -I -u -c \'import sys; sys.path[:0] = [".", "lib"]; import host; host.main()\' "$@"\n',
            0o755,
        )
        for line in (ROOT / "wheels.sha256").read_text().splitlines():
            digest, file = line.split()
            data = (wheels / file).read_bytes()
            if hashlib.sha256(data).hexdigest() != digest:
                raise ValueError("hash mismatch " + file)
            with zipfile.ZipFile(io.BytesIO(data)) as wheel:
                for name in wheel.namelist():
                    if not name.endswith("/"):
                        add(
                            "lib/" + name,
                            wheel.read(name),
                            0o755 if ".so" in name else 0o644,
                        )


if __name__ == "__main__":
    build(*map(Path, sys.argv[1:3]))
