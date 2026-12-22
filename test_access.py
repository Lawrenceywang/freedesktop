"""Login gate tests with disposable profiles and keys."""

import base64
import os
import unittest
from unittest.mock import patch

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

from desktop.access import Login, Profile
from desktop.envelope import room, seal
from desktop.signaling import Signaling, Settings


class LoginTest(unittest.TestCase):
    def setUp(self):
        self.profile = Profile("Guest-01", "001234")
        self.login = Login(self.profile)

    def request(self, pin, key):
        sid = os.urandom(16).hex()
        _, hello, _ = self.login.handle("H" + sid, ())
        data = base64.b64decode(hello[1:])
        pub = serialization.load_der_public_key(data[16:])
        box = pub.encrypt(
            data[:16] + (pin if isinstance(pin, bytes) else pin.encode()) + key,
            padding.OAEP(
                mgf=padding.MGF1(hashes.SHA256()),
                algorithm=hashes.SHA256(),
                label=sid.encode(),
            ),
        )
        return sid, "L" + sid + base64.b64encode(box).decode()

    def test_single_use(self):
        key = os.urandom(32)
        sid, login = self.request(self.profile.password, key)
        ice = ({"credential": "test-temporary-turn"},)
        _, reply, accepted = self.login.handle(login, ice)
        self.assertIsNone(accepted)
        self.assertNotIn(ice[0]["credential"], reply)
        sdp = "a=candidate:test typ host\r\na=fingerprint:test"
        wire = "O" + sid + seal(key, "offer", sid, sdp)
        self.assertEqual(self.login.handle(wire, ())[2], (key, sdp))
        self.assertIsNone(self.login.handle(wire, ())[2])
        self.assertEqual(self.login.handle(login, ())[1], "E")

    def test_login_throttle(self):
        with patch("desktop.access.time.monotonic", return_value=200):
            for i in range(5):
                _, wire = self.request("001235", os.urandom(32))
                self.assertEqual(self.login.handle(wire, ())[1], "E" if i < 4 else "B")
            self.assertEqual(self.login.handle("H" + "0" * 32, ())[1], "B")
        with patch("desktop.access.time.monotonic", return_value=261):
            self.assertTrue(self.login.handle("H" + "0" * 32, ())[1].startswith("P"))

    def test_reconnect_ticket_lifetime(self):
        def use(token):
            sid, request = self.request(token, os.urandom(32))
            return self.login.handle(request, ())[1][0]

        with patch("desktop.access.time.monotonic", return_value=100):
            token = base64.b64decode(self.login.issue_ticket())
            self.assertEqual(use(token), "E")  # active session
            self.login.disconnected()
            self.assertEqual(use(os.urandom(32)), "E")
            self.assertEqual(use(token), "A")
        with patch("desktop.access.time.monotonic", return_value=161):
            self.assertEqual(use(token), "E")
            fresh = base64.b64decode(self.login.issue_ticket())
            self.login.disconnected()
            self.assertEqual(use(token), "E")
            self.assertEqual(use(fresh), "A")
            self.login.revoke()
            self.assertEqual(use(fresh), "E")

    def test_discovery(self):
        public = Signaling(Settings(), self.profile)
        private = Signaling(Settings("https://example.org", "a" * 64), self.profile)
        self.assertEqual(public.room, room("guest-01", "001234"))
        self.assertNotEqual(public.room, room("guest-01", "000000"))
        self.assertEqual(private.room, room("guest-01"))
        self.assertNotEqual(private.room, public.room)
