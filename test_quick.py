"""Offline launcher tests. Never connects to a real desktop."""
from pathlib import Path
import asyncio
import io
import os
import runpy
import sys
import tempfile
from unittest.mock import Mock, patch
import zipfile

import host
import quick
from build_quick import build


def test(tmp):
    program = tmp / "freedesktop-quick.pyz"
    build(program)
    with zipfile.ZipFile(program) as bundle:
        assert bundle.testzip() is None
        assert "device.key" not in bundle.namelist()
        for name in bundle.namelist():
            assert b'content="FDP1.' not in bundle.read(name)
    home = tmp / "Test Home"
    app = home / ".local/share/freedesktop-quick"
    app.mkdir(mode=0o700,parents=True)
    sample = os.urandom(32)
    source = tmp / quick.HOST_FILE
    with zipfile.ZipFile(source,"x") as old:
        old.writestr("device.key",sample)
        old.writestr("__main__.py","raise AssertionError('must not execute old launcher')")
    assert quick.find_device(app,tmp,home) == source
    assert quick.device(app,source,False)==sample
    quick.install_launcher(program,app,home)
    menu=home/".local/share/applications/freedesktop-quick.desktop"
    assert "Terminal=true" in menu.read_text(encoding="utf8")
    assert not (home/".config/autostart").exists()
    assert quick.device(app,None,False)==sample
    assert (app/quick.PROGRAM).read_bytes()==program.read_bytes()
    device=Mock()
    async def serve(d,key,relay):
        assert d is device and key==sample and relay
        d.connected()
    with patch.object(host,"XInput",return_value=device),patch.object(host,"serve",serve), \
         patch.dict(os.environ,DISPLAY=":0",XDG_SESSION_TYPE="x11"), \
         patch.object(sys.stdin,"isatty",return_value=True),patch.object(sys.stdout,"isatty",return_value=True), \
         patch("builtins.input",side_effect=AssertionError("Unexpected terminal prompt")):
        host.run_host(sample)
    device.connected.assert_called_once()
    device.release.assert_called_once()
    device.d.close.assert_called_once()


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as t,patch.object(os,"getuid",lambda:Path(t).stat().st_uid,create=True):
        test(Path(t))
    print("PASS public package, upgrade, app menu and no terminal prompt")

