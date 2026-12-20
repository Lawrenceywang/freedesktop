"""X11 input for a single authenticated, explicitly enabled session."""
import json
import time

# Physical keys on standard Ubuntu evdev layouts (X keycodes).
KEYS = dict(Escape=9, Minus=20, Equal=21, Backspace=22, Tab=23, BracketLeft=34,
            BracketRight=35, Enter=36, ControlLeft=37, Semicolon=47, Quote=48,
            Backquote=49, ShiftLeft=50, Backslash=51, Comma=59, Period=60,
            Slash=61, ShiftRight=62, AltLeft=64, Space=65, CapsLock=66,
            F11=95, F12=96, NumpadEnter=104, ControlRight=105, AltRight=108,
            Home=110, ArrowUp=111, PageUp=112, ArrowLeft=113, ArrowRight=114,
            End=115, ArrowDown=116, PageDown=117, Insert=118, Delete=119,
            MetaLeft=133, MetaRight=134)
for start, row in [(24, "QWERTYUIOP"), (38, "ASDFGHJKL"), (52, "ZXCVBNM")]:
    KEYS.update({"Key"+c: start+i for i, c in enumerate(row)})
KEYS.update({"Digit"+c: 10+i for i, c in enumerate("1234567890")})
KEYS.update({"F"+str(i): 66+i for i in range(1, 11)})


class XInput:
    def __init__(self):
        from Xlib import display
        from Xlib.ext import xtest
        self.d = display.Display()
        if not self.d.has_extension("XTEST"):
            raise RuntimeError("当前 X11 会话没有 XTEST")
        self.fake = xtest.fake_input
        self.root = self.d.screen().root
        self.held = set()
        self.size_until = 0

    def press(self, kind, code, down):
        pair = (kind, code)
        if down:
            self.held.add(pair)
        elif pair in self.held:
            self.held.remove(pair)
        else:
            return
        self.fake(self.d, kind if down else kind+1, code)

    def release(self):
        for kind, code in list(self.held):
            self.press(kind, code, False)
        self.d.flush()

    def apply(self, a):
        from Xlib import X
        if a[0] == "mouse":
            _, x, y, act, button = a
            now = time.monotonic()
            if act != "move" or now >= self.size_until:
                self.size = self.root.get_geometry()
                self.size_until = now + .5
            size = self.size
            self.fake(self.d, X.MotionNotify, root=self.root.id,
                      x=int(max(0, min(1, x))*(size.width-1)),
                      y=int(max(0, min(1, y))*(size.height-1)))
            if act in ("down", "up") and button in (0, 1, 2):
                self.press(X.ButtonPress, button+1, act == "down")
        elif a[0] == "key" and a[1] in KEYS and isinstance(a[3], bool):
            self.press(X.KeyPress, KEYS[a[1]], a[3])
        elif a[0] == "scroll":
            for _ in range(min(4, abs(int(a[1])))):
                button = 4 if a[1] > 0 else 5
                self.press(X.ButtonPress, button, True)
                self.press(X.ButtonPress, button, False)
        self.d.flush()


class Session:
    def __init__(self, device, screen):
        self.device, self.screen = device, screen
        self.enabled = False
        self.last = time.monotonic()
        self.last_keyframe = 0

    def stop(self):
        self.enabled = False
        self.device.release()

    def consume(self, msg):
        if not isinstance(msg, str) or len(msg) > 512:
            return
        try:
            a = json.loads(msg)
            if not isinstance(a, list) or not a:
                return
            self.last = time.monotonic()
            if a[0] == "ping":
                return json.dumps(["pong", int(a[1]), self.screen.name, self.screen.cost])
            if a[0] == "enable":
                self.stop()
                self.enabled = a[1] is True
                print("键鼠已启用" if self.enabled else "仅观看", flush=True)
            elif a[0] == "release":
                self.device.release()
            elif a[0] == "keyframe":
                if self.last - self.last_keyframe > .5:
                    self.screen.force_key = True
                    self.last_keyframe = self.last
            elif a[0] == "mode" and type(a[1]) is int and a[1] in range(3):
                self.screen.mode = a[1]
            elif self.enabled:
                self.device.apply(a)
        except (TypeError, IndexError, ValueError, OverflowError):
            self.stop()
