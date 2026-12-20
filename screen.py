import asyncio
import time
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction

import av
from aiortc import MediaStreamTrack
from PIL import Image

# width, height, fps, target bps
MODES = [(960, 540, 20, 1100000), (1280, 720, 30, 2700000), (1280, 720, 30, 4500000)]


class Screen(MediaStreamTrack):
    kind = "video"

    def __init__(self, source=None, software=False):
        super().__init__()
        self.source = source
        self.software = software
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.grabber = self.codec = self.config = None
        self.mode = 1
        self.name = "H.264"
        self.start = self.next_frame = time.monotonic()
        self.cost = 0

    def capture(self):
        if self.source:
            return self.source()
        if self.grabber is None:
            from mss import mss
            self.grabber = mss(with_cursor=True)
        shot = self.grabber.grab(self.grabber.monitors[0])
        return Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")

    def encode(self, rgb, width, height, rate, bitrate, stamp):
        config = (width, height, rate, bitrate, self.software)
        if self.config != config:
            name = "libx264" if self.software else "h264_nvenc"
            codec = av.CodecContext.create(name, "w")
            codec.width, codec.height = width, height
            codec.bit_rate = bitrate
            codec.pix_fmt = "yuv420p"
            codec.time_base = Fraction(1, 90000)
            codec.framerate = Fraction(rate, 1)
            codec.gop_size = rate
            codec.max_b_frames = 0
            codec.options = ({"preset": "ultrafast", "tune": "zerolatency",
                              "profile": "baseline", "level": "3.1", "threads": "3"}
                             if self.software else
                             {"preset": "p2", "tune": "ull", "zerolatency": "1",
                              "delay": "0", "profile": "baseline", "level": "3.1"})
            codec.open()
            self.codec, self.config = codec, config
            self.name = "CPU · x264" if self.software else "NVIDIA · NVENC"
        frame = rgb.reformat(width=width, height=height, format="yuv420p")
        frame.pts, frame.time_base = stamp, Fraction(1, 90000)
        packets = self.codec.encode(frame)
        if not packets:
            raise RuntimeError("encoder buffered frame")
        return packets[0]

    def produce(self):
        t = time.monotonic()
        image = self.capture()
        w, h, rate, bitrate = MODES[self.mode]
        ratio = min(1, w/image.width, h/image.height)
        w, h = int(image.width*ratio)//2*2, int(image.height*ratio)//2*2
        rgb = av.VideoFrame.from_image(image)
        args = rgb, w, h, rate, bitrate, int((t-self.start)*90000)
        try:
            result = self.encode(*args)
        except Exception as err:
            if self.software:
                raise
            print("NVENC 不可用，切换到 CPU", type(err).__name__, flush=True)
            self.software = True
            result = self.encode(*args)
        self.cost = round((time.monotonic()-t)*1000)
        return result

    async def recv(self):
        await asyncio.sleep(max(0, self.next_frame - time.monotonic()))
        self.next_frame = time.monotonic() + 1/MODES[self.mode][2]
        return await asyncio.get_running_loop().run_in_executor(self.pool, self.produce)

    def cleanup(self):
        if self.grabber:
            self.grabber.close()
        self.codec = None

    def stop(self):
        if self.readyState == "live":
            super().stop()
            self.pool.submit(self.cleanup)
            self.pool.shutdown(wait=False)
