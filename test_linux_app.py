"""Exercise the Linux zipapp in a private Xvfb session, using an existing runtime.

Run python3 test_linux_app.py [--program FILE.pyz] [--runtime DIR].
Requires xvfb-run and Xvfb on PATH. No public signaling or real desktop.
"""

import argparse
import asyncio
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from unittest.mock import patch

APP = Path(".local/share/freedesktop-quick")
NAME = "freedesktop-quick.pyz"


def check_cpu(pid="self"):
    maps = Path(f"/proc/{pid}/maps").read_text()
    for library in ("libnvcuvid.so", "libnvidia-encode.so", "libcuda.so"):
        assert library not in maps, f"unexpected driver loaded: {library}"
    return maps


class LocalBroker(BaseHTTPRequestHandler):
    """Accept a wait request only, then block until the app closes the poll."""

    def do_GET(self):
        if (
            not self.path.startswith("/api/wait/")
            or self.headers.get("Authorization") != "Bearer " + "t" * 48
        ):
            self.send_error(403)
            return
        self.server.waiting.set()
        self.connection.settimeout(5)
        self.connection.recv(1)


def launch_installed(program, waiting):
    """Run the exact python3 entry point, without pre-imports or mocks."""
    from Xlib import X, display, protocol

    d = display.Display()
    waiting.clear()
    child = subprocess.Popen(["python3", str(program)])
    try:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            assert child.poll() is None, f"zipapp exited with {child.returncode}"
            for w in d.screen().root.query_tree().children:
                if w.get_attributes().map_state != X.IsViewable:
                    continue
                if w.get_wm_name() != "freedesktop":
                    continue
                assert waiting.wait(4), "no automatic registration with local broker"
                assert "libavcodec" not in check_cpu(child.pid)
                dedicated = program.parent / "freedesktop-linux"
                if dedicated.exists():
                    assert Path(f"/proc/{child.pid}/exe").resolve() == dedicated
                w.send_event(
                    protocol.event.ClientMessage(
                        window=w,
                        client_type=d.intern_atom("WM_PROTOCOLS"),
                        data=(
                            32,
                            [d.intern_atom("WM_DELETE_WINDOW"), X.CurrentTime, 0, 0, 0],
                        ),
                    )
                )
                d.flush()
                assert child.wait(timeout=3) == 0
                return
            time.sleep(0.05)
        raise AssertionError("the app window did not appear")
    finally:
        d.close()
        if child.poll() is None:
            child.terminate()
            child.wait(timeout=3)


def exercise(program):
    home = Path.home()
    assert home.name.startswith("fd-xvfb-")
    assert Path(os.environ["XAUTHORITY"]).is_relative_to(home)
    sys.path[:0] = [str(program), str(home / APP / "lib")]
    import host
    from desktop.window import GLib, Gtk, Window

    async def offline(device, profile, settings, status):
        # Keep the real XTEST device, GTK worker, capture pool and default codec.
        from desktop.video import Screen

        screen = Screen()
        try:
            assert getattr(screen, "software", True), "rebuild the CPU-only zipapp"
            for mode in (1, 0, 2, 1):
                screen.mode = mode
                packet = await screen.recv()
                assert packet.size > 0 and "x264" in screen.name
                check_cpu()
            status("captured")
            await asyncio.Future()
        finally:
            await screen.aclose()

    def steps():
        window = next(w for w in Gtk.Window.list_toplevels() if isinstance(w, Window))
        assert window.get_visible()
        check_cpu()
        for close_active in (False, True):
            # No simulated click on launch. Only the second start is manual.
            assert window.toggle.get_label() == "暂停共享"
            assert window.username.is_sensitive() and not window.username.get_editable()
            assert not window.password.is_sensitive()
            assert not window.password.get_visibility()
            while window.state.get_text() != "captured":
                assert window.worker is not None, window.state.get_text()
                yield
            if close_active:
                window.close()
                return
            window.toggle.clicked()
            while window.worker is not None:
                yield
            assert window.toggle.get_label() == "恢复共享"
            assert window.username.get_editable() and window.password.is_sensitive()
            window.hide()
            window.show()
            for _ in range(4):
                yield
                assert window.worker is None, "manual pause must persist"
            window.reveal(window.password)
            assert window.password.get_visibility()
            window.password.set_text("012345")
            window.username.set_text("test-login")
            window.toggle.clicked()
            assert window.worker.profile.password == "012345"
            assert window.worker.profile.username == "test-login"
            check_cpu()

    actions = steps()
    errors = []

    def tick():
        # PyGObject swallows exceptions from callbacks. Propagate them after quit.
        try:
            next(actions)
            return True
        except StopIteration:
            return False
        except Exception as exc:
            errors.append(exc)
            Gtk.main_quit()
            return False

    with ThreadingHTTPServer(("127.0.0.1", 0), LocalBroker) as server:
        server.waiting = threading.Event()
        config = home / ".config/freedesktop/config.json"
        config.parent.mkdir(parents=True, mode=0o700)
        config.write_text(
            json.dumps(
                {
                    "site": f"http://127.0.0.1:{server.server_port}",
                    "token": "t" * 48,
                }
            )
        )
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            sys.argv = [str(program), "--install"]
            with patch.object(host, "serve", offline):
                GLib.timeout_add(50, tick)
                runpy.run_path(str(program), run_name="__main__")
            if errors:
                raise errors[0]
            assert (home / APP / NAME).read_bytes() == program.read_bytes()
            check_cpu()
            for iteration in range(3):
                if iteration == 2:
                    dedicated = home / APP / "freedesktop-linux"
                    shutil.copyfile("/usr/bin/python3.10", dedicated)
                    dedicated.chmod(0o700)
                launch_installed(home / APP / NAME, server.waiting)
        finally:
            server.shutdown()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--program", type=Path, default=Path(__file__).with_name(NAME))
    parser.add_argument("--runtime", type=Path, default=Path.home() / APP / "lib")
    args = parser.parse_args()
    if not (args.runtime / "aiortc/__init__.py").is_file():
        parser.error("supply an existing Ubuntu 22.04 lib directory with --runtime")
    with tempfile.TemporaryDirectory(prefix="fd-xvfb-") as tmp:
        target = Path(tmp) / APP
        target.mkdir(parents=True)
        (target / "lib").symlink_to(args.runtime.resolve(), target_is_directory=True)
        # Do not inherit DISPLAY, D-Bus, user configuration, or service tokens.
        env = dict(
            PATH=os.environ["PATH"],
            HOME=tmp,
            TMPDIR=tmp,
            LANG="C.UTF-8",
            XDG_SESSION_TYPE="x11",
            GDK_BACKEND="x11",
            NO_AT_BRIDGE="1",
            GSETTINGS_BACKEND="memory",
        )
        subprocess.run(
            [
                "xvfb-run",
                "-a",
                "-s",
                "-screen 0 1280x720x24",
                "timeout",
                "25s",
                "/usr/bin/python3.10",
                "-I",
                "-B",
                "-X",
                "faulthandler",
                str(Path(__file__).resolve()),
                "--child",
                str(args.program.resolve()),
            ],
            env=env,
            cwd=tmp,
            check=True,
        )
    print(
        "PASS isolated zipapp install, automatic registration, pause/resume, capture and shutdown"
    )


if __name__ == "__main__":
    if sys.argv[1:2] == ["--child"]:
        exercise(Path(sys.argv[2]))
    else:
        main()
