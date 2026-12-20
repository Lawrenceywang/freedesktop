import asyncio
import json
import os
import unittest
from unittest.mock import Mock, patch
from PIL import Image
from host import answer, new_peer, Screen, Session
from pairing import seal, unseal, validate
from cryptography.exceptions import InvalidTag

class TestDirect(unittest.IsolatedAsyncioTestCase):
    def test_packed_bgra(self):
        import av
        from types import SimpleNamespace
        for width in (640, 642):
            video = Screen(software=True)
            raw = bytearray([15, 20, 230, 255]) * (width * 360)
            video.grabber = Mock(monitors=[0])
            video.grabber.grab.return_value = SimpleNamespace(
                raw=raw, size=(width, 360), width=width, height=360)
            try:
                decoder = av.CodecContext.create('h264', 'r')
                img = decoder.decode(video.produce())[0].to_image()
                self.assertEqual(img.size, (width, 360))
                self.assertGreater(img.getpixel((width - 3, 357))[0], 200)
                video.force_key = True
                self.assertTrue(video.produce().is_keyframe)
            finally:
                video.stop()

    def test_turn_requires_consent(self):
        key = os.urandom(32)
        sdp = "a=candidate:test typ relay\r\na=fingerprint:test"
        msg = seal(key, "offer", "3"*32, sdp, allow_turn=True)
        with self.assertRaises(ValueError):
            unseal(key, "offer", msg)
        self.assertEqual(unseal(key, "offer", msg, allow_turn=True)[1], sdp)

    def test_stream_integrity(self):
        from io import BytesIO
        from host import frame, read_frame, AESGCM
        key = AESGCM(os.urandom(32))
        packet = frame(key,0,b'["hello",2]',b'controls')
        self.assertEqual(read_frame(BytesIO(packet),key,0,b'controls'),b'["hello",2]')
        with self.assertRaises(InvalidTag):
            read_frame(BytesIO(packet),key,1,b'controls')
        with self.assertRaises(InvalidTag):
            read_frame(BytesIO(packet),key,0,b'video')
        with self.assertRaises(EOFError):
            read_frame(BytesIO(packet[:-1]),key,0,b'controls')
        with self.assertRaises(ValueError):
            read_frame(BytesIO(b'\xff'*4),key,0,b'controls')

    def test_nvenc_fallback(self):
        video = Screen(lambda: Image.new("RGB",(640,360),"navy"))
        try:
            original = video.encode
            def simulate(*args):
                if not video.software:
                    raise RuntimeError("simulated missing GPU")
                return original(*args)
            video.encode = simulate
            self.assertGreater(video.produce().size, 0)
            self.assertIn("x264", video.name)
        finally:
            video.stop()

    def test_auth(self):
        k = os.urandom(32)
        sdp = "a=candidate:test typ host\r\na=fingerprint:test"
        data = seal(k,"offer","0"*32,sdp)
        self.assertEqual(unseal(k,"offer",data),("0"*32,sdp))
        with self.assertRaises(InvalidTag):
            unseal(k,"answer",data)
        with self.assertRaises(InvalidTag):
            unseal(os.urandom(32),"offer",data)
        with patch("pairing.time.time", return_value=0):
            with self.assertRaises(ValueError):
                unseal(k,"offer",data)
        with self.assertRaises(ValueError):
            validate(sdp.replace("typ host","typ relay"))

    def test_input(self):
        device = Mock()
        s = Session(device, Mock())
        msg = '["key","KeyE","e",true]'
        s.consume(msg)
        device.apply.assert_not_called()
        s.consume('["enable",true]')
        s.consume(msg)
        s.stop()
        s.consume(msg)
        device.apply.assert_called_once_with(json.loads(msg))
        self.assertGreaterEqual(device.release.call_count, 2)

    async def test_h264(self):
        patcher = patch("aioice.ice.get_host_addresses", return_value=["127.0.0.1"])
        patcher.start()
        self.addCleanup(patcher.stop)
        client, host = new_peer(False), new_peer(False)
        video = Screen(lambda: Image.new("RGB",(640,360),"navy"),software=True)
        session = Session(Mock(), video)
        end, pong = asyncio.Event(), asyncio.Event()
        try:
            receiver = client.addTransceiver("video",direction="recvonly").receiver
            channel = client.createDataChannel("controls")
            @channel.on("open")
            def opened():
                channel.send('["ping",36]')
            @channel.on("message")
            def reply(data):
                if json.loads(data)[:2] == ["pong",36]:
                    pong.set()
            await client.setLocalDescription(await client.createOffer())
            sdp = await answer(host,client.localDescription.sdp,video,session,end)
            self.assertIn("H264",sdp)
            self.assertNotIn("VP8",sdp)
            from aiortc import RTCSessionDescription
            await client.setRemoteDescription(RTCSessionDescription(type="answer",sdp=sdp))
            await asyncio.wait_for(pong.wait(),8)
            for _ in range(4):
                frame = await asyncio.wait_for(receiver.track.recv(),6)
                self.assertEqual((frame.width,frame.height),(640,360))
            self.assertGreater(frame.to_image().getpixel((10,10))[2],90)
        finally:
            await client.close()
            await host.close()
            video.stop()

if __name__ == "__main__":
    unittest.main(verbosity=2)
