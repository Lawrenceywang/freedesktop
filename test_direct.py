import asyncio
import json
import os
import unittest
from unittest.mock import Mock, patch
from PIL import Image
from desktop.peer import answer, new_peer, receiver_level
from desktop.session import Session
from desktop.video import Screen, output_format
from desktop.x11 import XInput
from desktop.envelope import seal, unseal
from cryptography.exceptions import InvalidTag


class TestDirect(unittest.IsolatedAsyncioTestCase):
    def test_packed_bgra(self):
        import av
        from types import SimpleNamespace

        for width in (640, 642):
            video = Screen()
            raw = bytearray([15, 20, 230, 255]) * (width * 360)
            video.grabber = Mock(
                monitors=[dict(width=width, height=360, left=0, top=0)]
            )
            video.grabber.grab.return_value = SimpleNamespace(
                raw=raw, size=(width, 360), width=width, height=360
            )
            try:
                decoder = av.CodecContext.create("h264", "r")
                img = decoder.decode(video.produce())[0].to_image()
                self.assertEqual(img.size, (width, 360))
                self.assertGreater(img.getpixel((width - 3, 357))[0], 200)
                video.force_key = True
                self.assertTrue(video.produce().is_keyframe)
            finally:
                video.stop()

    def test_resolution_limits(self):
        self.assertEqual(output_format(2, 1920, 1080, 42)[:3], (1920, 1080, 60))
        self.assertEqual(output_format(2, 1920, 1080, 40)[:3], (1920, 1080, 30))
        self.assertEqual(output_format(2, 1920, 1080, 31)[:3], (1280, 720, 30))
        self.assertEqual(output_format(3, 1440, 2560, 50)[:3], (1440, 2560, 30))
        self.assertEqual(output_format(3, 1280, 720, 50)[:2], (1280, 720))
        offer = "a=fmtp:101 level-asymmetry-allowed=1;profile-level-id=42e01f;max-recv-level=e032"
        answer = "m=video 1234 UDP/TLS/RTP/SAVPF 101 102"
        self.assertEqual(receiver_level(offer, answer), 50)
        self.assertEqual(
            receiver_level(offer.replace("allowed=1", "allowed=0"), answer), 31
        )

    def test_display_coordinates(self):
        device = object.__new__(XInput)
        device.d = Mock()
        device.root = Mock(id=321)
        device.fake = Mock()
        region = dict(left=1920, top=120, width=1920, height=1080)
        for x, y, expected in [
            (0, 0, (1920, 120)),
            (0.5, 0.5, (2880, 660)),
            (1, 1, (3839, 1199)),
        ]:
            device.apply(["mouse", x, y, "move", 0, 4], region)
            point = device.fake.call_args.kwargs
            self.assertEqual((point["x"], point["y"]), expected)

    def test_desktop_text(self):
        # Exercise actual x264 decode with small high-contrast glyphs, not a
        # solid color which stays legible even after a severe downscale.
        import av
        from PIL import ImageChops, ImageDraw, ImageFont, ImageStat

        image = Image.new("RGB", (1920, 1080), "#171b22")
        draw = ImageDraw.Draw(image)
        font = ImageFont.load_default(size=14)
        for row in range(32):
            draw.text(
                (20, 12 + row * 22),
                f"{row:04d}   $ python3 -m unittest test_direct.TestDirect.test_desktop_text",
                fill="#eeeeee",
                font=font,
            )
        screen = Screen(lambda: image)
        try:
            decoded = (
                av.CodecContext.create("h264", "r")
                .decode(screen.produce())[0]
                .to_image()
            )
            self.assertEqual(decoded.size, image.size)
            crop = (20, 12, 435, 710)
            diff = ImageChops.difference(
                image.convert("L").crop(crop), decoded.convert("L").crop(crop)
            )
            self.assertLess(ImageStat.Stat(diff).rms[0], 15)
        finally:
            screen.stop()

    async def test_direct_refuses_relay(self):
        with self.assertRaises(ValueError):
            await answer(
                None, "a=candidate:test typ relay", None, None, None, direct=True
            )

    def test_motion_order(self):
        device = Mock()
        session = Session(device, Mock(requested=1, selected=1, region=None))
        session.consume('["enable",true,1]')
        session.consume('["mouse",0,0,"move",0,6]', motion=True)
        session.consume('["mouse",0,0,"down",0,5]')
        session.consume('["mouse",0,0,"up",0,7]')
        session.consume('["mouse",1,1,"move",0,4]', motion=True)
        session.consume('["key","KeyA",true]', motion=True)
        session.consume('["release",9]')
        session.consume('["mouse",1,1,"move",0,8]', motion=True)
        self.assertEqual(
            [c.args[0][3] for c in device.apply.call_args_list], ["move", "down", "up"]
        )
        self.assertEqual(session.screen.changed.set.call_count, 3)

    def test_probe_pixels(self):
        import av

        screen = Screen(lambda: Image.new("RGB", (896, 504), "gray"))
        try:
            decoder = av.CodecContext.create("h264", "r")
            for bit in [1, 0, None]:
                screen.probe = bit
                img = decoder.decode(screen.produce())[0].to_image()
                row = [img.getpixel((x, 8))[1] for x in (8, 24, 40)]
                if bit is None:
                    self.assertTrue(all(95 < x < 155 for x in row))
                else:
                    self.assertEqual([int(x > 150) for x in row], [bit, 1 - bit, bit])
        finally:
            screen.stop()

    async def test_default_encoder_and_mode_switches(self):
        import av
        from aiortc.mediastreams import MediaStreamError

        image = Image.new("RGB", (1280, 720), "navy")
        video = Screen(lambda: image)
        try:
            for mode in (1, 2, 0, 1):
                video.mode = mode
                packet = await video.recv()
                self.assertTrue(packet.is_keyframe)
                self.assertEqual(video.codec.name, "libx264")
                self.assertEqual(
                    len(av.CodecContext.create("h264", "r").decode(packet)), 1
                )
        finally:
            await video.aclose()
        self.assertIsNone(video.codec)
        self.assertIsNone(video.scaler)
        with self.assertRaises(MediaStreamError):
            await video.recv()

    def test_auth(self):
        k = os.urandom(32)
        sdp = "a=candidate:test typ host\r\na=fingerprint:test"
        data = seal(k, "offer", "0" * 32, sdp)
        self.assertEqual(unseal(k, "offer", data), ("0" * 32, sdp))
        with self.assertRaises(InvalidTag):
            unseal(k, "answer", data)
        with self.assertRaises(InvalidTag):
            unseal(os.urandom(32), "offer", data)
        with patch("desktop.envelope.time.time", return_value=0):
            with self.assertRaises(ValueError):
                unseal(k, "offer", data)
        with self.assertRaises(ValueError):
            unseal(k, "offer", seal(k, "offer", "invalid", sdp))

    def test_input(self):
        device = Mock()
        s = Session(device, Mock())
        msg = '["key","KeyE",true]'
        s.consume(msg)
        device.apply.assert_not_called()
        s.consume('["enable",true,0]')
        s.consume(msg)
        s.stop()
        s.consume(msg)
        device.apply.assert_called_once_with(json.loads(msg))
        self.assertGreaterEqual(device.release.call_count, 2)

    def test_watchdog_and_background(self):
        device = Mock()
        screen = Mock(cost=3, mode=1)
        screen.name = "CPU"
        session = Session(device, screen)
        session.consume('["enable",true,1]')
        self.assertEqual(json.loads(session.consume('["ping",10]'))[:2], ["pong", 10])
        start = session.last
        self.assertTrue(session.watchdog(start + 3))
        self.assertTrue(session.enabled)
        self.assertTrue(session.watchdog(start + 7))
        self.assertFalse(session.enabled)
        self.assertTrue(session.needs_sync)
        self.assertFalse(session.watchdog(start + 19))
        session.consume('["visible",false]')
        self.assertTrue(session.screen.hidden)
        self.assertTrue(session.watchdog(start + 60))
        self.assertFalse(session.watchdog(start + 91))
        session.consume('["enable",true,2]')
        self.assertFalse(session.enabled)
        session.consume('["visible",true]')
        self.assertTrue(session.screen.force_key)
        self.assertFalse(session.screen.hidden)
        self.assertFalse(session.enabled)

    def test_unordered_heartbeat_cannot_authorize_input(self):
        screen = Mock(cost=3, mode=1)
        screen.name = "CPU"
        s = Session(Mock(), screen)
        s.consume('["ping",500]')
        ordered = s.last_control
        s.consume('["enable",true,2]', motion=True)
        self.assertFalse(s.enabled)
        self.assertEqual(
            json.loads(s.consume('["pulse",520]', motion=True)),
            ["pulse", 520, 500, False],
        )
        self.assertEqual(s.last_control, ordered)

    async def test_h264(self):
        await self.check_h264("127.0.0.1")

    async def test_ipv6_h264(self):
        import socket

        try:
            with socket.socket(socket.AF_INET6, socket.SOCK_DGRAM) as sock:
                sock.bind(("::1", 0))
        except OSError:
            self.skipTest("IPv6 loopback unavailable")
        await self.check_h264("::1")

    async def check_h264(self, ip):
        patcher = patch("aioice.ice.get_host_addresses", return_value=[ip])
        patcher.start()
        self.addCleanup(patcher.stop)
        client, host = new_peer(stun=None), new_peer(stun=None)
        video = Screen(lambda: Image.new("RGB", (640, 360), "navy"))
        session = Session(Mock(), video)
        end, pong = asyncio.Event(), asyncio.Event()
        try:
            receiver = client.addTransceiver("video", direction="recvonly").receiver
            channel = client.createDataChannel("controls")

            @channel.on("open")
            def opened():
                channel.send('["ping",36]')

            @channel.on("message")
            def reply(data):
                if json.loads(data)[:2] == ["pong", 36]:
                    pong.set()

            await client.setLocalDescription(await client.createOffer())
            # Chrome's bundled offer carries candidates only on video. Check
            # the host can initiate ICE before the browser gets its answer.
            first, app = client.localDescription.sdp.split("m=application", 1)
            app = "".join(
                line
                for line in app.splitlines(keepends=True)
                if not line.startswith(("a=candidate:", "a=end-of-candidates"))
            )
            offer = first + "m=application" + app
            sdp = await answer(host, offer, video, session, end, public=True)
            transport = host.getTransceivers()[0].sender.transport.transport
            self.assertIs(transport, host.sctp.transport.transport)
            self.assertEqual([c.ip for c in transport.getRemoteCandidates()], [ip])
            self.assertIn("H264", sdp)
            self.assertNotIn("VP8", sdp)
            from aiortc import RTCSessionDescription

            await client.setRemoteDescription(
                RTCSessionDescription(type="answer", sdp=sdp)
            )
            await asyncio.wait_for(pong.wait(), 8)
            for _ in range(4):
                frame = await asyncio.wait_for(receiver.track.recv(), 6)
                self.assertEqual((frame.width, frame.height), (640, 360))
            self.assertGreater(frame.to_image().getpixel((10, 10))[2], 90)
        finally:
            await client.close()
            await host.close()
            video.stop()


if __name__ == "__main__":
    unittest.main(verbosity=2)
