"""JPEG rectangle updates for the ordered HTTP fallback."""

import io
import time

import av
from av.video.reformatter import Interpolation
from PIL import Image, ImageChops

from .video import Screen

# Width, height, frames/s, JPEG payload bits/s, quality. Keep text in 4:4:4
# at desktop resolution, pacing large changes instead of queuing screenshots.
RELAY_MODES = (
    (960, 540, 18, 2_800_000, 78),
    (1280, 720, 18, 5_000_000, 82),
    (1920, 1080, 15, 8_000_000, 86),
    (1920, 1080, 15, 12_000_000, 91),
)
MAX_JPEG = 1024 * 1024
REFRESH_SECONDS = 15


def _rgb(frame, width, height):
    if frame.height > frame.width:
        width, height = height, width
    scale = min(1, width / frame.width, height / frame.height)
    size = max(1, round(frame.width * scale)), max(1, round(frame.height * scale))
    if isinstance(frame, av.VideoFrame):
        if scale == 1 and frame.format.name == "bgra":
            # Copy the visible rows before Screen reuses its capture surface.
            plane = frame.planes[0]
            return Image.frombytes(
                "RGB", size, memoryview(plane), "raw", "BGRX", plane.line_size, 1
            )
        return frame.to_image(
            width=size[0],
            height=size[1],
            interpolation=Interpolation.BILINEAR,
            threads=4,
        )
    if scale < 1:
        frame = frame.resize(size, Image.Resampling.BILINEAR)
    return frame.convert("RGB")


def _jpeg(image, quality):
    # Noisy full-screen content may exceed the wire limit at text quality.
    for q, subsampling in ((quality, 0), (64, 2), (40, 2), (12, 2)):
        buffer = io.BytesIO()
        image.save(buffer, "JPEG", quality=q, subsampling=subsampling)
        if buffer.tell() <= MAX_JPEG:
            return buffer.getvalue()
    raise ValueError("JPEG update exceeds the relay frame limit")


class RelayScreen(Screen):
    """Apply updates in order. If an update is discarded, request a full frame."""

    def __init__(self, source=None):
        super().__init__(source)
        self.name = "CPU · JPEG"
        self._previous = None
        self._refresh_at = self._budget_at = 0

    def period(self):
        return 0.5 if self.hidden else 1 / RELAY_MODES[self.mode][2]

    def produce(self):
        start = time.monotonic()
        mode, probe, force = self.mode, self.probe, self.force_key
        self.force_key = False
        width, height, fps, bitrate, quality = RELAY_MODES[mode]
        image = _rgb(self.capture(), width, height)
        w, h = image.size
        if probe is not None and w >= 48 and h >= 16:
            for x, value in zip((0, 16, 32), (probe, 1 - probe, probe)):
                image.paste((255 * value,) * 3, (x, 0, x + 16, 16))

        config = (w, h, fps, bitrate)
        full = (0, 0, w, h)
        box = full
        if (
            not force
            and self._previous is not None
            and self.config == config
            and self._sampled == self._encoded_display
            and start < self._refresh_at
        ):
            box = ImageChops.difference(image, self._previous).getbbox()
            if box:
                # Align patches to JPEG blocks so edges stay consistent.
                x, y, right, bottom = box
                box = (
                    x & ~15,
                    y & ~15,
                    min(w, (right + 15) & ~15),
                    min(h, (bottom + 15) & ~15),
                )

        x = y = 0
        data = b""
        if box:
            x, y = box[:2]
            data = _jpeg(image if box == full else image.crop(box), quality)
            if box == full:
                self._refresh_at = start + REFRESH_SECONDS
        self._previous = image
        self.config = config
        self._encoded_display = self._sampled
        self.cost = round((time.monotonic() - start) * 1000, 1)
        return w, h, x, y, data

    async def recv(self):
        frame = await super().recv()
        self._budget_at = (
            max(self._budget_at, time.monotonic()) + 8 * len(frame[-1]) / self.config[3]
        )
        self.next_frame = max(self.next_frame, self._budget_at)
        return frame

    def cleanup(self):
        self._previous = None
        super().cleanup()
