import asyncio
import time
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction

import av
from aiortc import MediaStreamTrack
from aiortc.mediastreams import MediaStreamError
from av.video.reformatter import Interpolation, VideoReformatter

from .viewer import mask_viewer, overlap

# Bounding box, preferred frame rate, and VBV ceiling (bits per second).
# Preserve text at native scale. Do not spend bits upscaling small desktops.
MODES = (
    (960, 540, 45, 2_800_000),
    (1280, 720, 60, 6_000_000),
    (1920, 1080, 60, 12_000_000),
    (2560, 1440, 30, 18_000_000),
)


def output_format(mode, width, height, max_level):
    # Limit both frame size and macroblocks per second to the decoder's level.
    ceiling = 3 if max_level >= 50 else 2 if max_level >= 40 else 1
    w, h, rate, bitrate = MODES[min(mode, ceiling)]
    if height > width:
        w, h = h, w
    ratio = min(1, w / width, h / height)
    w, h = int(width * ratio) // 2 * 2, int(height * ratio) // 2 * 2
    blocks = ((w + 15) // 16) * ((h + 15) // 16)
    for level, size, speed in (
        (31, 3600, 108000),
        (32, 5120, 216000),
        (40, 8192, 245760),
        (42, 8704, 522240),
        (50, 22080, 589824),
    ):
        if level > max_level:
            break
        if blocks <= size and (blocks * rate <= speed or level == max_level):
            return (
                w,
                h,
                min(rate, speed // blocks),
                min(bitrate, 14_000_000) if level <= 31 else bitrate,
                f"{level // 10}.{level % 10}",
            )
    raise ValueError("Unsupported video format")


def draw_probe(frame, bit):
    """A temporary alternating luma pattern for the browser's return-path timer."""
    if frame.width < 48 or frame.height < 16:
        return
    plane = frame.planes[0]
    y = memoryview(plane)
    pattern = b"".join(
        bytes([235 if value else 16]) * 16 for value in (bit, 1 - bit, bit)
    )
    for row in range(16):
        offset = row * plane.line_size
        y[offset : offset + 48] = pattern


class Screen(MediaStreamTrack):
    kind = "video"

    def __init__(self, source=None):
        super().__init__()
        self.source = source
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="screen")
        self._cleanup = None
        self.grabber = self.codec = self.config = None
        self.mode = 2
        self.max_level = 50
        self.monitors = []
        self.viewer = None
        self.local_displays = set()
        self.primary = self.selected = self.requested = self._sampled = 0
        self._encoded_display = None
        self.name = "H.264"
        self.start = self.next_frame = time.monotonic()
        self.cost = 0
        self.surface = None
        self.scaler = None
        self.force_key = False
        self.probe = None
        self.hidden = False
        self.changed = asyncio.Event()

    def _open(self):
        if self.source or self.monitors:
            return
        if self.grabber is None:
            from mss import MSS

            self.grabber = MSS(with_cursor=True)
        areas = self.grabber.monitors
        # Index 0 is the virtual desktop, not the primary display. Keep it as
        # an explicit overview, never the default on a multi-monitor host.
        physical = sorted(areas[1:] or [areas[0]], key=lambda m: (m["left"], m["top"]))
        # Some X servers expose one 32:9 framebuffer for two adjacent outputs.
        # Keep the entire desktop available via the overview in that case.
        if len(physical) == 1 and physical[0]["width"] >= 3 * physical[0]["height"]:
            area = physical[0]
            half = area["width"] // 2
            physical = [
                dict(area, width=half, is_primary=True),
                dict(
                    area,
                    left=area["left"] + half,
                    width=area["width"] - half,
                    is_primary=False,
                ),
            ]
        self.monitors = [areas[0], *physical]
        self.primary = next(
            (i for i, m in enumerate(physical, 1) if m.get("is_primary")), 1
        )
        self.selected = self.requested = self.primary

    async def prepare(self):
        await asyncio.get_running_loop().run_in_executor(self.pool, self._open)

    @property
    def region(self):
        return self.monitors[self.selected] if self.monitors else None

    def locate_viewer(self, bounds, *, initial=False):
        if bounds == self.viewer:
            return
        self.viewer = bounds
        local = set()
        for i, region in enumerate(self.monitors[1:], 1):
            box = overlap(region, bounds)
            if box and box[2] - box[0] > 32 and box[3] - box[1] > 32:
                local.add(i)
        self.changed.set()
        if local != self.local_displays:
            self.local_displays = local
            if initial and self.selected in local:
                other = next(
                    (i for i in range(1, len(self.monitors)) if i not in local), None
                )
                if other is not None:
                    self.selected = self.requested = other
            elif self.requested == self.selected:
                self.emit("display")

    def display_info(self):
        items = [
            {
                "id": i,
                "left": m["left"],
                "top": m["top"],
                "local": i in self.local_displays,
                "width": m["width"],
                "height": m["height"],
                "primary": i == self.primary,
            }
            for i, m in enumerate(self.monitors[1:], 1)
        ]
        return ["displays", items, self.selected]

    def select_display(self, index):
        if type(index) is not int or not 0 <= index < len(self.monitors):
            return False
        self.requested = index
        self.changed.set()
        return index != self.selected

    def capture(self):
        if self.source:
            return self.source()
        self._open()
        self._sampled = self.requested
        shot = self.grabber.grab(self.monitors[self._sampled])
        # MSS already supplies packed BGRA. Keep a single aligned FFmpeg
        # surface in the capture worker, avoiding a full-resolution RGB round trip.
        if (
            self.surface is None
            or (self.surface.width, self.surface.height) != shot.size
        ):
            self.surface = av.VideoFrame(shot.width, shot.height, "bgra")
        plane = self.surface.planes[0]
        row = shot.width * 4
        if plane.line_size == row:
            plane.update(shot.raw)
        else:
            target, source = memoryview(plane), memoryview(shot.raw)
            for y in range(shot.height):
                p = y * plane.line_size
                target[p : p + row] = source[y * row : (y + 1) * row]
        mask_viewer(self.surface, overlap(self.monitors[self._sampled], self.viewer))
        return self.surface

    def encode(self, rgb, width, height, rate, bitrate, level, stamp, probe):
        config = (width, height, rate, bitrate)
        if self.config != config:
            # Do not probe NVENC in this process. A native driver fault can
            # terminate GTK and WebRTC before a Python fallback can run.
            codec = av.CodecContext.create("libx264", "w")
            codec.width, codec.height = width, height
            codec.bit_rate = bitrate
            codec.pix_fmt = "yuv420p"
            codec.time_base = Fraction(1, 90000)
            codec.framerate = Fraction(rate, 1)
            codec.gop_size = rate * 3
            codec.max_b_frames = 0
            codec.options = {
                "preset": "superfast",
                "tune": "zerolatency",
                "profile": "baseline",
                "level": level,
                "threads": "6",
                "crf": "17",
                "x264-params": (
                    f"rc-lookahead=0:scenecut=0:vbv-maxrate={bitrate // 1000}"
                    f":vbv-bufsize={bitrate // 3000}"
                ),
            }
            codec.open()
            self.codec, self.config = codec, config
            self.name = "CPU · x264"
        if self.scaler is None:
            self.scaler = VideoReformatter()
        frame = self.scaler.reformat(
            rgb,
            width=width,
            height=height,
            format="yuv420p",
            interpolation=Interpolation.FAST_BILINEAR,
            threads=4,
        )
        if probe is not None:
            draw_probe(frame, probe)
        if self.force_key or self._sampled != self._encoded_display:
            self.force_key = False
            frame.pict_type = av.video.frame.PictureType.I
        frame.pts, frame.time_base = stamp, Fraction(1, 90000)
        packets = self.codec.encode(frame)
        if not packets:
            raise RuntimeError("encoder buffered frame")
        self._encoded_display = self._sampled
        return packets[0]

    def produce(self):
        started = time.perf_counter()
        t = time.monotonic()
        # Snapshot before capture so a probe cannot tag an older frame.
        probe = self.probe
        image = self.capture()
        fmt = output_format(self.mode, image.width, image.height, self.max_level)
        rgb = (
            image
            if isinstance(image, av.VideoFrame)
            else av.VideoFrame.from_image(image)
        )
        result = self.encode(rgb, *fmt, int((t - self.start) * 90000), probe)
        self.cost = round((time.perf_counter() - started) * 1000, 1)
        return result

    def period(self):
        if self.hidden:
            return 0.5
        return 1 / (self.config[2] if self.config else MODES[self.mode][2])

    async def recv(self):
        if self.readyState != "live":
            raise MediaStreamError
        hidden = self.hidden
        period = self.period()
        loop = asyncio.get_running_loop()
        delay = self.next_frame - time.monotonic()
        if delay > 0:
            timer = loop.call_later(delay, self.changed.set)
            try:
                await self.changed.wait()
            finally:
                timer.cancel()
            # Let an input edge pull the next sample forward, but borrow at
            # most 10 ms from the following slot. Motion cannot flood the encoder.
            if self.hidden != hidden:
                self.next_frame = time.monotonic()
                period = self.period()
            earliest = self.next_frame - min(0.010, period * 0.6)
            if earliest > time.monotonic():
                await asyncio.sleep(earliest - time.monotonic())
        if self.readyState != "live":
            raise MediaStreamError
        self.changed.clear()
        # One capture in flight. Skip missed slots after a stall.
        now = time.monotonic()
        self.next_frame = max(self.next_frame + period, now + period * 0.8)
        packet = await loop.run_in_executor(self.pool, self.produce)
        # Publish the new input coordinates only once the first frame exists.
        if self.selected != self._sampled:
            self.selected = self._sampled
            self.emit("display")
        return packet

    def cleanup(self):
        # Release the X11 connection and the FFmpeg objects on their owner thread.
        try:
            if self.grabber is not None:
                self.grabber.close()
        finally:
            self.grabber = self.codec = self.surface = self.scaler = None

    def stop(self):
        if self.readyState == "live":
            super().stop()
            self.changed.set()
            self._cleanup = self.pool.submit(self.cleanup)
            self.pool.shutdown(wait=False)

    async def aclose(self):
        """Wait for a pending capture and its cleanup before the next connection."""
        self.stop()
        await asyncio.to_thread(self.pool.shutdown, wait=True)
        self._cleanup.result()
