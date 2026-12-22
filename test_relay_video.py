"""JPEG fallback tests using generated frames and a fake X11 capture source."""

import io
import random
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

import av
from aiortc.mediastreams import MediaStreamError
from PIL import Image, ImageDraw, ImageChops, ImageStat

from desktop.relay_video import DETAIL_JPEG, MAX_JPEG, RelayScreen


def decode(frame):
    with Image.open(io.BytesIO(frame[-1])) as patch:
        assert patch.format == "JPEG"
        return patch.convert("RGB")


class TestRelayVideo(unittest.IsolatedAsyncioTestCase):
    def test_static_delta_refresh(self):
        image = Image.new("RGB", (321, 203), "white")
        screen = RelayScreen(lambda: image)
        self.addCleanup(screen.stop)
        first = screen.produce()
        self.assertEqual(first[:4], (321, 203, 0, 0))
        canvas = decode(first)
        self.assertEqual(canvas.size, image.size)
        self.assertEqual(screen.produce(), (321, 203, 0, 0, b""))
        # A source can reuse the same buffer, even at the right and bottom edges.
        image.paste("red", (291, 178, 321, 203))
        update = screen.produce()
        patch = decode(update)
        x, y = update[2:4]
        self.assertGreater(x, 0)
        self.assertGreater(y, 0)
        self.assertEqual((x + patch.width, y + patch.height), canvas.size)
        canvas.paste(patch, (x, y))
        self.assertGreater(canvas.getpixel((320, 202))[0], 220)
        self.assertLess(canvas.getpixel((320, 202))[1], 25)
        self.assertFalse(screen.produce()[-1])
        screen.force_key = True
        self.assertEqual(decode(screen.produce()).size, canvas.size)
        self.assertFalse(screen.force_key)
        screen.mode = 3  # Same size, higher quality.
        self.assertEqual(decode(screen.produce()).size, canvas.size)
        self.assertFalse(screen.produce()[-1])
        screen._refresh_at = 0
        self.assertEqual(decode(screen.produce()).size, canvas.size)

    def test_resolution_and_text(self):
        image = Image.new("RGB", (1920, 1080), "#151515")
        draw = ImageDraw.Draw(image)
        draw.text((4, 4), "Small text, 0123456789", fill="#eaeaea")
        screen = RelayScreen(lambda: image)
        self.addCleanup(screen.stop)
        full = decode(screen.produce())
        self.assertEqual(full.size, image.size)
        crop = (0, 0, 145, 20)
        diff = ImageChops.difference(image.crop(crop), full.crop(crop))
        self.assertLess(max(ImageStat.Stat(diff).rms), 12)
        image = av.VideoFrame.from_image(image.transpose(Image.Transpose.ROTATE_90))
        screen.mode = 1
        self.assertEqual(decode(screen.produce()).size, (720, 1280))
        screen.mode = 0
        self.assertEqual(decode(screen.produce()).size, (540, 960))

    def test_probe_does_not_modify_source(self):
        source = Image.new("RGB", (96, 64), "gray")
        screen = RelayScreen(lambda: source)
        self.addCleanup(screen.stop)
        for bit in (0, 1, None):
            screen.probe = bit
            update = decode(screen.produce())
            samples = [update.getpixel((x, 8))[1] for x in (8, 24, 40)]
            if bit is None:
                self.assertTrue(all(100 < n < 155 for n in samples))
            else:
                self.assertEqual([int(n > 150) for n in samples], [bit, 1 - bit, bit])
            self.assertEqual(source.getpixel((8, 8)), (128, 128, 128))

    def test_refinement_keeps_edits_and_recovers_text(self):
        image = Image.frombytes(
            "RGB", (960, 540), random.Random(42).randbytes(960 * 540 * 3)
        )
        image.paste("black", (0, 0, 480, 40))
        ImageDraw.Draw(image).text(
            (8, 6), "Small text on a noisy desktop", fill="white"
        )
        screen = RelayScreen(lambda: image)
        self.addCleanup(screen.stop)
        first = screen.produce()
        canvas = decode(first)
        self.assertEqual(canvas.size, image.size)
        self.assertLessEqual(len(first[-1]), MAX_JPEG)
        self.assertTrue(screen._details)

        # One input keeps changing near the bottom while the top is refined.
        # Each patch must be current even after temporarily deferring the edit.
        for i in range(100):
            if i < 8:
                image.paste("red", (0, 510, 12 + i * 10, 540))
            if i == 8:
                image.paste("lime", (932, 520, 960, 540))
                image.paste("blue", (2, 100, 15, 115))
            frame = screen.produce()
            if not frame[-1]:
                break
            self.assertLessEqual(len(frame[-1]), DETAIL_JPEG)
            canvas.paste(decode(frame), frame[2:4])
        else:
            self.fail("Stationary desktop never finished refining")
        # An aligned, fully refined canvas matches a single full-quality JPEG.
        encoded = io.BytesIO()
        image.save(encoded, "JPEG", quality=86, subsampling=0)
        reference = decode((encoded.getvalue(),))
        self.assertIsNone(ImageChops.difference(canvas, reference).getbbox())
        self.assertFalse(screen.produce()[-1])

    def test_distant_changes_do_not_starve(self):
        image = Image.new("RGB", (960, 540), "white")
        screen = RelayScreen(lambda: image)
        self.addCleanup(screen.stop)
        canvas = decode(screen.produce())
        image.paste("blue", (916, 510, 960, 540))
        for color in ("black", "red"):
            image.paste(color, (0, 0, 24, 24))
            frame = screen.produce()
            patch = decode(frame)
            self.assertLess(patch.width, 100)
            canvas.paste(patch, frame[2:4])
        self.assertLess(canvas.getpixel((938, 524))[0], 20)
        self.assertGreater(canvas.getpixel((938, 524))[2], 215)
        self.assertTrue(screen.produce()[-1])  # Final red edit still pending.
        self.assertFalse(screen.produce()[-1])

    def test_no_stale_detail_after_mode_change_or_new_full_frame(self):
        image = Image.frombytes(
            "RGB", (1920, 1080), random.Random(123).randbytes(1920 * 1080 * 3)
        )
        screen = RelayScreen(lambda: image)
        self.addCleanup(screen.stop)
        self.assertLessEqual(len(screen.produce()[-1]), MAX_JPEG)
        image = image.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
        update = screen.produce()
        self.assertEqual(decode(update).size, image.size)
        self.assertLessEqual(len(update[-1]), MAX_JPEG)
        self.assertTrue(screen._details)
        screen.mode = 1
        update = screen.produce()
        self.assertEqual(decode(update).size, (1280, 720))
        self.assertLessEqual(len(update[-1]), MAX_JPEG)
        self.assertTrue(screen._details)
        image.paste("lime", (0, 0, *image.size))
        screen.force_key = True
        self.assertEqual(decode(screen.produce()).size, (1280, 720))
        self.assertFalse(screen.produce()[-1])
        self.assertFalse(screen._details)

    async def test_noisy_frame_pacing_and_cleanup(self):
        image = Image.frombytes(
            "RGB", (1920, 1080), random.Random(42).randbytes(1920 * 1080 * 3)
        )
        screen = RelayScreen(lambda: image)
        try:
            await screen.prepare()
            screen.mode = 3
            frame = await screen.recv()
            self.assertLessEqual(len(frame[-1]), MAX_JPEG)
            self.assertEqual(decode(frame).size, (1920, 1080))
            self.assertLessEqual(MAX_JPEG, 160 * 1024)
            self.assertGreaterEqual(
                screen.next_frame - screen.start, 8 * len(frame[-1]) / 12_000_000
            )
            self.assertIn("JPEG", screen.name)
            screen.hidden = True
            self.assertGreaterEqual(screen.period(), 0.5)
        finally:
            await screen.aclose()
        self.assertIsNone(screen._previous)
        self.assertFalse(screen._details)
        with self.assertRaises(MediaStreamError):
            await screen.recv()

    async def test_same_size_switch_and_mask(self):
        # Identical pictures on both monitors still require a fresh full frame.
        left = dict(left=0, top=0, width=162, height=100)
        right = dict(left=162, top=0, width=162, height=100)
        grabber = Mock(monitors=[dict(left, width=324), left, right])
        grabber.grab.return_value = SimpleNamespace(
            width=162,
            height=100,
            size=(162, 100),
            raw=b"\x08\x08\xff\xff" * (162 * 100),
        )
        screen = RelayScreen()
        screen.grabber = grabber
        events = []
        screen.on("display", lambda: events.append(screen.selected))
        try:
            await screen.prepare()
            self.assertEqual(decode(await screen.recv()).size, (162, 100))
            self.assertTrue(screen.select_display(2))
            self.assertEqual(screen.selected, 1)
            self.assertEqual(decode(await screen.recv()).size, (162, 100))
            self.assertEqual(events, [2])
            self.assertEqual(screen.region, right)
            screen.locate_viewer((172, 10, 60, 50))
            masked = decode(await screen.recv())
            self.assertLess(masked.getpixel((40, 35))[0], 60)
            screen.locate_viewer(None)
            restored = decode(await screen.recv())
            self.assertGreater(restored.getpixel((40, 35))[0], 220)
        finally:
            await screen.aclose()
        grabber.close.assert_called_once_with()
