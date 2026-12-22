"""JPEG rectangle updates for the ordered HTTP fallback."""

import io
import time
from collections import deque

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
MAX_JPEG = 144 * 1024
DETAIL_JPEG = 30 * 1024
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


class _TooLarge(Exception):
    pass


class _Buffer(io.BytesIO):
    """Stop the encoder early instead of compressing megabytes we cannot send."""

    def __init__(self, limit):
        super().__init__()
        self.limit = limit

    def write(self, data):
        if self.tell() + len(data) > self.limit:
            raise _TooLarge
        return super().write(data)


def _jpeg(image, quality, limit=MAX_JPEG, subsampling=0):
    buffer = _Buffer(limit)
    try:
        image.save(buffer, "JPEG", quality=quality, subsampling=subsampling)
    except _TooLarge:
        return None
    return buffer.getvalue()


def _preview(image):
    # Keep the canvas and input coordinates fixed, even on the first frame.
    for quality in (42, 16):
        data = _jpeg(image, quality, subsampling=2)
        if data:
            return data
    soft = image.reduce(4).resize(image.size, Image.Resampling.BILINEAR)
    data = _jpeg(soft, 26, subsampling=2)
    if data:
        return data
    # Bound even pathological noise by using one color per 16x16 JPEG unit.
    small = image.reduce(16)
    coarse = small.resize(
        (small.width * 16, small.height * 16), Image.Resampling.NEAREST
    )
    data = _jpeg(coarse.crop((0, 0, *image.size)), 35, subsampling=2)
    if not data:
        raise ValueError("JPEG preview exceeds the relay frame limit")
    return data


def _changed_box(image, previous, lower):
    diff = ImageChops.difference(image, previous)
    box = diff.getbbox()
    if not box:
        return None
    x, y, right, bottom = box
    # Distant cursor positions can enclose an entire unchanged wallpaper.
    # Alternate the two halves so an animated cursor cannot starve other edits.
    if (right - x) * (bottom - y) > 16 * 1024:
        if right - x > bottom - y:
            mid = (x + right) // 2
            region = (mid, y, right, bottom) if lower else (x, y, mid, bottom)
        else:
            mid = (y + bottom) // 2
            region = (x, mid, right, bottom) if lower else (x, y, right, mid)
        part = diff.crop(region).getbbox()
        if part and (part[2] - part[0]) * (part[3] - part[1]) < 16 * 1024:
            left, top = region[:2]
            x, y, right, bottom = (
                left + part[0],
                top + part[1],
                left + part[2],
                top + part[3],
            )
    # Align to JPEG blocks so edges stay consistent.
    return (
        x & ~15,
        y & ~15,
        min(image.width, (right + 15) & ~15),
        min(image.height, (bottom + 15) & ~15),
    )


class RelayScreen(Screen):
    """Apply updates in order. If an update is discarded, request a full frame."""

    def __init__(self, source=None):
        super().__init__(source)
        self.name = "CPU · JPEG"
        self._previous = None
        self._refresh_at = self._budget_at = 0
        self._details = deque()
        self._small_changes = 0
        self._lower = False

    def period(self):
        return 0.5 if self.hidden else 1 / RELAY_MODES[self.mode][2]

    def _refine(self, image, quality, dirty=None):
        # Queue coordinates only. Always sample the latest image so cursor
        # movement and edits during refinement cannot be rolled back.
        # Unsent edits stay dirty in _previous. Don't duplicate them in
        # the queue, which could otherwise grow on every mouse movement.
        work = deque([dirty]) if dirty else self._details
        while True:
            box = work.popleft()
            patch = image.crop(box)
            if dirty and box != dirty:
                if not ImageChops.difference(patch, self._previous.crop(box)).getbbox():
                    continue
            data = _jpeg(patch, quality, DETAIL_JPEG)
            if data:
                return box, patch, data
            x, y, right, bottom = box
            if bottom - y > 16:
                mid = y + max(16, ((bottom - y) // 2) & ~15)
                work.appendleft((x, mid, right, bottom))
                work.appendleft((x, y, right, mid))
            elif right - x > 16:
                mid = x + max(16, ((right - x) // 2) & ~15)
                work.appendleft((mid, y, right, bottom))
                work.appendleft((x, y, mid, bottom))
            else:
                raise ValueError("JPEG detail exceeds the relay frame limit")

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
            box = _changed_box(image, self._previous, self._lower)

        if box == full:
            self._details.clear()
            self._small_changes = 0
        elif box and self._details:
            self._small_changes += 1

        data = b""
        if self._details and not self.hidden and (not box or self._small_changes >= 4):
            self._small_changes = 0
            box, patch, data = self._refine(image, quality)
        elif box and self._details:
            self._lower = not self._lower
            box, patch, data = self._refine(image, quality, box)
        elif box:
            self._lower = not self._lower if box != full else False
            patch = image if box == full else image.crop(box)
            data = _jpeg(patch, quality)
            if box == full:
                self._refresh_at = start + REFRESH_SECONDS
            if not data:
                data = _preview(patch)
                # Rebuild the list on a new preview, never accumulate stale
                # patches or blur a stationary detailed desktop every 15 s.
                self._refresh_at = float("inf")
                self._details = deque(
                    (0, y, w, min(y + 128, h)) for y in range(0, h, 128)
                )
        if box == full:
            self._previous = image
        elif data:
            # Only acknowledge pixels sent. Other edits remain dirty, even
            # when a detail strip was sent instead of the latest change.
            self._previous.paste(patch, box)
        x, y = box[:2] if data else (0, 0)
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
        self._details.clear()
        super().cleanup()
