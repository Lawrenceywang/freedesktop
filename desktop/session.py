"""A single WebRTC session owns the pressed keys and the video track."""

import json
import math
import time

from .viewer import viewer_bounds

RELEASE_AFTER = 4
LIVE_TIMEOUT = 18
BACKGROUND_TIMEOUT = 90


class Session:
    def __init__(self, device, screen):
        self.device = device
        self.screen = screen
        self.connected = self.enabled = False
        self.last = self.last_control = time.monotonic()
        self.last_stamp = None
        self.hidden = self.needs_sync = False
        self.last_keyframe = 0
        self.sequence = -1
        self.viewer_marker = None
        self.next_lookup = 0

    def follow_viewer(self, marker):
        self.viewer_marker = marker
        bounds = viewer_bounds(self.device, marker)
        self.screen.locate_viewer(bounds, initial=True)
        self.next_lookup = time.monotonic() + 0.5

    def stop(self):
        self.enabled = False
        self.device.release()

    def watchdog(self, now):
        """Release stuck keys promptly, independently of the transport timeout."""
        if self.viewer_marker and not self.hidden and now >= self.next_lookup:
            bounds = viewer_bounds(self.device, self.viewer_marker)
            self.screen.locate_viewer(bounds)
            self.next_lookup = now + (0.5 if bounds else 3)
        if now - self.last_control >= RELEASE_AFTER and self.enabled:
            self.stop()
            self.needs_sync = True
        timeout = BACKGROUND_TIMEOUT if self.hidden else LIVE_TIMEOUT
        return now - self.last < timeout

    def consume(self, msg, *, motion=False):
        if not isinstance(msg, str) or len(msg) > 1024:
            return
        try:
            event = json.loads(msg)
            if isinstance(event, list):
                return self.handle(event, motion)
        except (ValueError, TypeError, OverflowError, RecursionError):
            if not motion:
                self.stop()
            return

    def handle(self, event, motion):
        # A late, unordered move must never move the pointer back after a click.
        # Button transitions always run on the reliable ordered channel.
        if motion and len(event) == 2 and event[0] == "pulse" and type(event[1]) is int:
            # The unordered lane can still confirm the last ordered ping
            # when a lost packet delays the reliable return path.
            self.last = time.monotonic()
            return json.dumps(["pulse", event[1], self.last_stamp, self.needs_sync])
        if motion and not (
            len(event) == 6 and event[0] == "mouse" and event[3] == "move"
        ):
            return
        match event:
            case ["ping", int(stamp)]:
                self.last = self.last_control = time.monotonic()
                self.last_stamp = stamp
                return json.dumps(
                    [
                        "pong",
                        stamp,
                        self.screen.name,
                        self.screen.cost,
                        self.screen.mode,
                        self.needs_sync,
                    ]
                )
            case ["enable", bool(value), int(seq)]:
                self.stop()
                self.sequence = max(self.sequence, seq)
                self.enabled = value and not self.hidden
                self.needs_sync = False
            case ["visible", bool(visible)]:
                self.hidden = self.screen.hidden = not visible
                self.screen.next_frame = time.monotonic()
                self.screen.changed.set()
                if self.hidden:
                    self.stop()
                else:
                    self.screen.force_key = True
            case ["release", int(seq)]:
                self.sequence = max(self.sequence, seq)
                self.device.release()
            case ["display", int(index)]:
                self.device.release()
                if not self.screen.select_display(index):
                    return json.dumps(self.screen.display_info())
            case ["mode", int(mode)] if type(mode) is int and mode in range(4):
                self.screen.mode = mode
            case ["probe", bit] if bit in (None, 0, 1):
                self.screen.probe = bit
                self.screen.changed.set()
            case ["keyframe"]:
                if time.monotonic() - self.last_keyframe > 0.3:
                    self.screen.force_key = True
                    self.last_keyframe = time.monotonic()
            case _ if not self.enabled:
                return
            case ["mouse", x, y, action, button, int(seq)]:
                if not (math.isfinite(x) and math.isfinite(y) and button in (0, 1, 2)):
                    return
                if action == "move" and seq <= self.sequence:
                    return
                if action not in ("down", "up", "move"):
                    return
                self.sequence = max(self.sequence, seq)
                self.apply(event)
            case ["key", str(), bool()] | ["scroll", int()]:
                self.apply(event)
            case ["text", str(text)] if 0 < len(text) <= 32:
                self.apply(event)

    def apply(self, event):
        if event[0] == "mouse":
            if self.screen.requested != self.screen.selected:
                return
            region = self.screen.region
            bounds = self.screen.viewer
            if region is not None and isinstance(bounds, tuple):
                left, top, width, height = bounds
                x = region["left"] + round(
                    max(0, min(1, event[1])) * (region["width"] - 1)
                )
                y = region["top"] + round(
                    max(0, min(1, event[2])) * (region["height"] - 1)
                )
                if left <= x < left + width and top <= y < top + height:
                    if event[3] == "up":
                        self.device.release()
                    return
            self.device.apply(event, region)
        else:
            self.device.apply(event)
        self.screen.changed.set()
