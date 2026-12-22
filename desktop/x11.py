"""X11 input for a single authenticated, explicitly enabled session."""

import time

# Physical keys on standard Ubuntu evdev layouts (X keycodes).
KEYS = dict(
    Escape=9,
    Minus=20,
    Equal=21,
    Backspace=22,
    Tab=23,
    BracketLeft=34,
    BracketRight=35,
    Enter=36,
    ControlLeft=37,
    Semicolon=47,
    Quote=48,
    Backquote=49,
    ShiftLeft=50,
    Backslash=51,
    Comma=59,
    Period=60,
    Slash=61,
    ShiftRight=62,
    AltLeft=64,
    Space=65,
    CapsLock=66,
    F11=95,
    F12=96,
    NumpadEnter=104,
    ControlRight=105,
    AltRight=108,
    Home=110,
    ArrowUp=111,
    PageUp=112,
    ArrowLeft=113,
    ArrowRight=114,
    End=115,
    ArrowDown=116,
    PageDown=117,
    Insert=118,
    Delete=119,
    MetaLeft=133,
    MetaRight=134,
    NumLock=77,
    NumpadMultiply=63,
    NumpadAdd=86,
    NumpadSubtract=82,
    NumpadDivide=106,
    NumpadDecimal=91,
    Numpad0=90,
    Numpad1=87,
    Numpad2=88,
    Numpad3=89,
    Numpad4=83,
    Numpad5=84,
    Numpad6=85,
    Numpad7=79,
    Numpad8=80,
    Numpad9=81,
)
for start, row in [(24, "QWERTYUIOP"), (38, "ASDFGHJKL"), (52, "ZXCVBNM")]:
    KEYS.update({"Key" + c: start + i for i, c in enumerate(row)})
KEYS.update({"Digit" + c: 10 + i for i, c in enumerate("1234567890")})
KEYS.update({"F" + str(i): 66 + i for i in range(1, 11)})


# US evdev symbols for the phone's text field. Physical keyboards use key codes.
ASCII = {" ": ("Space", False), "\n": ("Enter", False), "\t": ("Tab", False)}
for code, pair in zip(
    "Backquote Minus Equal BracketLeft BracketRight Backslash Semicolon Quote Comma Period Slash".split(),
    ["`~", "-_", "=+", "[{", "]}", "\\|", ";:", "'\"", ",<", ".>", "/?"],
):
    ASCII[pair[0]], ASCII[pair[1]] = (code, False), (code, True)
for char in "abcdefghijklmnopqrstuvwxyz":
    ASCII[char] = ("Key" + char.upper(), False)
    ASCII[char.upper()] = ("Key" + char.upper(), True)
for number, symbol in zip("1234567890", "!@#$%^&*()"):
    ASCII[number], ASCII[symbol] = ("Digit" + number, False), ("Digit" + number, True)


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
        self.fake(self.d, kind if down else kind + 1, code)

    def release(self):
        for kind, code in list(self.held):
            self.press(kind, code, False)
        self.d.flush()

    def type_text(self, text):
        """Send committed IME text without reading or replacing the user's clipboard."""
        from Xlib import X

        self.release()
        for char in text:
            if char in ASCII:
                key, shift = ASCII[char]
                if shift:
                    self.press(X.KeyPress, KEYS["ShiftLeft"], True)
                self.tap(key)
                if shift:
                    self.press(X.KeyPress, KEYS["ShiftLeft"], False)
            elif char.isprintable():
                # GTK / IBus Unicode entry, including non-BMP code points.
                self.press(X.KeyPress, KEYS["ControlLeft"], True)
                self.press(X.KeyPress, KEYS["ShiftLeft"], True)
                self.tap("KeyU")
                self.press(X.KeyPress, KEYS["ShiftLeft"], False)
                self.press(X.KeyPress, KEYS["ControlLeft"], False)
                for digit in format(ord(char), "X"):
                    self.tap(("Digit" if digit.isdigit() else "Key") + digit)
                self.tap("Space")

    def tap(self, key):
        from Xlib import X

        self.press(X.KeyPress, KEYS[key], True)
        self.press(X.KeyPress, KEYS[key], False)

    def close(self):
        try:
            self.release()
        finally:
            self.d.close()

    def apply(self, a, region=None):
        from Xlib import X

        if a[0] == "mouse":
            _, x, y, act, button, *_ = a
            if region is not None:
                left, top = region["left"], region["top"]
                width, height = region["width"], region["height"]
            else:
                now = time.monotonic()
                if now >= self.size_until:
                    self.size = self.root.get_geometry()
                    self.size_until = now + 0.5
                left = top = 0
                width, height = self.size.width, self.size.height
            self.fake(
                self.d,
                X.MotionNotify,
                root=self.root.id,
                x=left + round(max(0, min(1, x)) * (width - 1)),
                y=top + round(max(0, min(1, y)) * (height - 1)),
            )
            if act in ("down", "up") and button in (0, 1, 2):
                self.press(X.ButtonPress, button + 1, act == "down")
        elif a[0] == "key" and a[1] in KEYS:
            self.press(X.KeyPress, KEYS[a[1]], a[2])
        elif a[0] == "text":
            self.type_text(a[1])
        elif a[0] == "scroll":
            for _ in range(min(4, abs(int(a[1])))):
                button = 4 if a[1] > 0 else 5
                self.press(X.ButtonPress, button, True)
                self.press(X.ButtonPress, button, False)
        self.d.flush()
