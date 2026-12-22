"""Offline relay protocol and transport-selection tests. No sockets or desktop."""

import asyncio
import base64
import json
import os
import struct
import unittest
from unittest.mock import AsyncMock, Mock, patch

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

import host
from desktop import relay
from desktop.envelope import seal, unseal
from desktop.signaling import Settings


SDP = "v=0\r\na=candidate:local typ host\r\na=fingerprint:sha-256 AA\r\n"
OFFER = SDP + "a=x-fd-https:1\r\n"
VIEWER = "a=x-fd-viewer:0123456789abcdef\r\n"
HTTPS = {"transport": "https-v1", "viewer": VIEWER}


class PacketTest(unittest.TestCase):
    def setUp(self):
        self.cipher = AESGCM(os.urandom(32))

    def control(self, seq, batch):
        nonce = seq.to_bytes(12, "big")
        payload = json.dumps(batch).encode()
        return base64.b64encode(self.cipher.encrypt(nonce, payload, b"fd3/control"))

    def test_control_sequence_and_direction(self):
        batch = [["ack", 0], ["text", "你好"]]
        wire = self.control(1, batch)
        self.assertEqual(relay.decode_batch(self.cipher, 1, wire), batch)
        with self.assertRaises(InvalidTag):
            relay.decode_batch(self.cipher, 2, wire)
        with self.assertRaises(InvalidTag):
            self.cipher.decrypt(
                (1).to_bytes(12, "big"), base64.b64decode(wire), b"fd3/video"
            )

    def test_video_framing(self):
        # Use a sequence number that also exercises the high word in the web reader.
        seq = (1 << 32) + 9
        frame = (1920, 1080, 32, 48, b"jpeg-patch")
        events = [["pong", 17], ["resume", "test-ticket"]]
        wire = relay.video_packet(self.cipher, seq, frame, events)
        self.assertEqual(struct.unpack(">I", wire[:4])[0], len(wire) - 4)
        nonce = seq.to_bytes(12, "big")
        plain = self.cipher.decrypt(nonce, wire[4:], b"fd3/video")
        end = 2 + struct.unpack(">H", plain[:2])[0]
        self.assertEqual(json.loads(plain[2:end]), [*frame[:4], events])
        self.assertEqual(plain[end:], frame[-1])
        with self.assertRaises(InvalidTag):
            self.cipher.decrypt((9).to_bytes(12, "big"), wire[4:], b"fd3/video")
        with self.assertRaises(InvalidTag):
            self.cipher.decrypt(nonce, wire[4:], b"fd3/control")
        # A video packet with a padded heartbeat exceeds the control size cap.
        # A small image-only patch gets through that cap but must fail its tag.
        small = relay.video_packet(self.cipher, seq + 1, frame, [])
        with self.assertRaises(InvalidTag):
            relay.decode_batch(self.cipher, seq + 1, base64.b64encode(small[4:]))

    def test_heartbeat_flush_and_control_receipt(self):
        frame = (1280, 720, 0, 0, b"")
        wire = relay.video_packet(self.cipher, 8, frame, [["pong", 100]], 4)
        self.assertEqual(len(wire), 16 * 1024)
        data = self.cipher.decrypt((8).to_bytes(12, "big"), wire[4:], b"fd3/video")
        size = struct.unpack(">H", data[:2])[0]
        self.assertEqual(
            json.loads(data[2 : size + 2]), [1280, 720, 0, 0, [["pong", 100]], 4]
        )
        self.assertEqual(data[size + 2 :], b"")

    def test_https_route_reuses_local_proxy(self):
        with (
            patch.object(relay, "HTTPSConnection") as connect,
            patch.object(relay, "proxy_bypass", return_value=False),
            patch.object(
                relay, "getproxies", return_value={"https": "http://127.0.0.1:7897"}
            ),
        ):
            client = relay.control_connection()
            connect.assert_called_once_with("127.0.0.1", 7897, timeout=18)
            client.set_tunnel.assert_called_once_with("ppng.io", 443)
        with (
            patch.object(relay, "proxy_bypass", return_value=False),
            patch.object(
                relay,
                "getproxies",
                return_value={"https": "http://user:pass@localhost:8080"},
            ),
        ):
            self.assertIsNone(relay.control_connection())

    def test_cancel_while_control_socket_is_connecting(self):
        client = relay.HttpClient()
        conn = Mock(sock=None)
        conn.request.side_effect = lambda *args, **kwargs: client.close()
        with patch.object(relay, "control_connection", return_value=conn):
            with self.assertRaises(ConnectionAbortedError):
                relay.get_batch(client, "https://ppng.io/test", 1, self.cipher)
        conn.close.assert_called_once()
        conn.getresponse.assert_not_called()

    def test_packet_limits(self):
        valid = [["ping", 7]] * 32
        self.assertEqual(
            relay.decode_batch(self.cipher, 0, self.control(0, valid)), valid
        )
        for seq, batch in enumerate(
            ([], {}, [[]], [[1]], ["ping"], valid + [["bye"]], [["text", "x" * 4096]]),
            start=1,
        ):
            with self.subTest(seq=seq), self.assertRaises(ValueError):
                relay.decode_batch(self.cipher, seq, self.control(seq, batch))
        for wire in (b"not-base64!", b"A" * 5601):
            with self.assertRaises(ValueError):
                relay.decode_batch(self.cipher, 0, wire)
        with self.assertRaises(ValueError):
            relay.video_packet(self.cipher, 8, (1, 1, 0, 0, b""), [["x" * 65536]])

    def test_explicit_relay_request_shape(self):
        key, sid = os.urandom(32), "a" * 32
        self.assertEqual(
            unseal(key, "offer", seal(key, "offer", sid, HTTPS)), (sid, HTTPS)
        )
        for bad in (
            {"transport": "https-v1"},
            {**HTTPS, "transport": "other"},
            {**HTTPS, "viewer": VIEWER + "unexpected"},
            {**HTTPS, "url": "other"},
        ):
            with self.subTest(request=bad), self.assertRaises(ValueError):
                unseal(key, "offer", seal(key, "offer", sid, bad))


class RelayTest(unittest.IsolatedAsyncioTestCase):
    async def test_invalid_hello_does_not_open_the_desktop(self):
        with (
            patch.object(relay, "HttpClient"),
            patch.object(relay, "RelayScreen") as capture,
            patch.object(relay.asyncio, "to_thread", return_value=[["hello", 2]]),
            self.assertRaisesRegex(ValueError, "handshake"),
        ):
            await relay.run_relay(
                Mock(),
                os.urandom(64),
                viewer="",
                connected=Mock(),
                revoke=Mock(),
                confirm_ticket=Mock(),
            )
        capture.assert_not_called()

    async def test_no_input_or_ticket_before_valid_frame_ack(self):
        for first in (
            ["enable", True, 1],
            ["ack", -1],
            ["ack", 0],
            ["ack", True],
            ["ack"],
        ):
            # recv never produces a frame, so even frame zero cannot be acknowledged.
            screen = Mock(
                monitors=[],
                prepare=AsyncMock(),
                aclose=AsyncMock(),
                recv=AsyncMock(side_effect=asyncio.Event().wait),
            )
            device, connected = Mock(), Mock()

            def read(client, url, seq, cipher):
                if seq == 0:
                    return [["hello", 1]]
                return [first] if seq == 1 else [["bye"]]

            async def local_io(fn, *args):
                if fn is relay.stream_video:
                    await asyncio.Event().wait()  # canceled by run_relay
                return fn(*args)

            with (
                self.subTest(first=first),
                patch.object(relay, "HttpClient"),
                patch.object(relay, "RelayScreen", return_value=screen),
                patch.object(relay, "get_batch", side_effect=read),
                patch.object(relay.asyncio, "to_thread", side_effect=local_io),
            ):
                with self.assertRaises(ValueError):
                    await relay.run_relay(
                        device,
                        os.urandom(64),
                        viewer="",
                        connected=connected,
                        confirm_ticket=Mock(),
                        revoke=Mock(),
                    )
                connected.assert_not_called()
                device.apply.assert_not_called()
                screen.aclose.assert_awaited_once()

    async def negotiate(self, settings, request, used=False):
        async def share(device, offer, ice, reply, **options):
            await reply(SDP)
            return used

        self.device, self.login = Mock(), Mock()
        respond = AsyncMock()
        with (
            patch("desktop.peer.share", side_effect=share) as self.share,
            patch("desktop.relay.run_relay") as self.fallback,
        ):
            await host.connect_viewer(
                self.device, settings, request, (), respond, self.login, Mock()
            )
        respond.assert_awaited_once()
        return respond.await_args.args[0]

    async def test_restricted_routes_never_use_public_relay(self):
        for settings in (
            Settings(direct=True),
            Settings("https://desk.example", "a" * 32),
        ):
            with self.subTest(settings=settings):
                result = await self.negotiate(settings, HTTPS)
                self.assertEqual(result, {"error": "direct-only"})
                self.share.assert_not_awaited()
                self.fallback.assert_not_awaited()
                self.assertEqual(await self.negotiate(settings, OFFER), SDP)
                self.assertEqual(
                    self.share.await_args.kwargs["direct"], settings.direct
                )
                self.fallback.assert_not_awaited()

    async def test_legacy_sdp_does_not_opt_into_relay(self):
        for offer in (SDP, SDP + "a=x-fd-https:10\r\n"):
            self.assertEqual(await self.negotiate(Settings(), offer), SDP)
            self.share.assert_awaited_once()
            self.fallback.assert_not_awaited()

    async def test_direct_retry_negotiation(self):
        first = OFFER + "a=x-fd-retry:1\r\n"
        second = OFFER + "a=x-fd-retry:2\r\n"
        for settings in (Settings(), Settings(direct=True)):
            result = await self.negotiate(settings, first)
            self.assertEqual(result, {"sdp": SDP, "retry": True})
            self.fallback.assert_not_awaited()
            result = await self.negotiate(settings, second)
            if settings.direct:
                self.assertEqual(result, SDP)
                self.fallback.assert_not_awaited()
            else:
                self.assertIn("relay", result)
                self.fallback.assert_awaited_once()
        private = Settings("https://desk.example", "a" * 32)
        self.assertEqual(await self.negotiate(private, first), SDP)
        self.fallback.assert_not_awaited()

    async def test_connected_peer_does_not_fall_back_on_disconnect(self):
        reply = await self.negotiate(Settings(), OFFER, used=True)
        self.assertEqual(reply["sdp"], SDP)
        self.share.assert_awaited_once()
        self.fallback.assert_not_awaited()

    async def test_failed_ice_and_explicit_relay_use_the_announced_credentials(self):
        for request in (OFFER, HTTPS):
            with self.subTest(request=request):
                reply = await self.negotiate(Settings(), request)
                if request == HTTPS:
                    self.share.assert_not_awaited()
                    self.assertIsNone(reply["sdp"])
                else:
                    self.share.assert_awaited_once()
                    self.assertEqual(reply["sdp"], SDP)
                secret = base64.b64decode(reply["relay"], validate=True)
                self.assertEqual(len(secret), 64)
                self.assertNotEqual(
                    relay.endpoint(secret[:32]), relay.endpoint(secret[32:])
                )
                self.fallback.assert_awaited_once()
                args, kwargs = self.fallback.await_args
                self.assertEqual(args, (self.device, secret))
                self.assertEqual(
                    kwargs["viewer"], VIEWER if request == HTTPS else OFFER
                )
                self.login.issue_ticket.assert_not_called()
                self.assertIs(
                    kwargs["connected"](), self.login.issue_ticket.return_value
                )
                self.assertIs(kwargs["revoke"], self.login.revoke)


if __name__ == "__main__":
    unittest.main()
