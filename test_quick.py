"""Package and lifecycle checks. No launcher is installed outside temp folders."""

from pathlib import Path
import tempfile
import unittest
import zipfile

import quick
from desktop.access import Profile
from build_quick import build, page, ROOT


class TestQuick(unittest.TestCase):
    def test_build(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            program = folder / quick.PROGRAM
            build(program)
            with zipfile.ZipFile(program) as bundle:
                self.assertIsNone(bundle.testzip())
                self.assertNotIn("device.key", bundle.namelist())
                self.assertIn("desktop/peer.py", bundle.namelist())
            self.assertEqual(program.read_bytes(), (ROOT / quick.PROGRAM).read_bytes())
            self.assertEqual(page(), (ROOT / "docs/index.html").read_text())
            self.assertEqual(page(), (ROOT / "freedesktop.html").read_text())
            home = folder / "Test Home"
            app = home / ".local/share/freedesktop-quick"
            app.mkdir(mode=0o700, parents=True)
            quick.install_launcher(program, app, home)
            menu = home / ".local/share/applications/freedesktop-quick.desktop"
            self.assertIn("Terminal=false", menu.read_text())
            self.assertFalse((home / ".config/autostart").exists())
            self.assertEqual((app / quick.PROGRAM).read_bytes(), program.read_bytes())

    def test_dedicated_executable_must_match_system_python(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            system = folder / "python3"
            local = folder / "freedesktop-linux"
            system.write_bytes(b"system")
            self.assertEqual(quick.interpreter(folder, system), system)
            local.write_bytes(b"system")
            local.chmod(0o700)
            self.assertEqual(quick.interpreter(folder, system), local)
            local.write_bytes(b"forged")
            self.assertEqual(quick.interpreter(folder, system), system)
            local.write_bytes(b"system")
            local.chmod(0o777)
            self.assertEqual(quick.interpreter(folder, system), system)

    def test_profile(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config/profile.json"
            original = Profile.load(path)
            self.assertEqual(original, Profile.load(path))
            self.assertRegex(original.password, r"^[0-9]{6}$")
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            new = Profile("主机-2", "001234")
            new.save(path)
            self.assertEqual(Profile.load(path), new)
            for pin in ["123", "1234567", "abcdef"]:
                with self.assertRaises(ValueError):
                    Profile("username", pin)


if __name__ == "__main__":
    unittest.main(verbosity=2)
