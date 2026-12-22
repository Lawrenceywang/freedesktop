"""Find the browser showing this session on the host's own X11 desktop."""

import re


def _candidates(display, root, window_type):
    # EWMH lists contain client windows even with a reparenting window manager.
    # The focused window is normally the only one we need to inspect.
    seen = set()
    for name in ("_NET_ACTIVE_WINDOW", "_NET_CLIENT_LIST_STACKING", "_NET_CLIENT_LIST"):
        atom = display.get_atom(name, only_if_exists=True)
        if not atom:
            continue
        prop = root.get_property(
            atom, window_type, 0, 1 if name == "_NET_ACTIVE_WINDOW" else 256
        )
        if not prop or prop.format != 32 or not prop.value:
            continue
        for wid in reversed(prop.value):
            if wid and wid not in seen:
                seen.add(wid)
                yield display.create_resource_object("window", wid)
        if name != "_NET_ACTIVE_WINDOW":
            return

    # A bare X server (including Xvfb) has no EWMH client list.
    for window in reversed(root.query_tree().children):
        if window.id not in seen:
            yield window


def viewer_bounds(device, marker) -> tuple[int, int, int, int] | None:
    """Return only a visible matching window's root-relative client rectangle."""
    if not isinstance(marker, str) or not re.fullmatch(
        r"\[FD-[0-9a-fA-F]{16}\]", marker
    ):
        return None
    token = marker.encode("ascii")
    try:
        from Xlib import X, Xatom

        display, root = device.d, device.root
        name = display.get_atom("_NET_WM_NAME", only_if_exists=True)
        for window in _candidates(display, root, Xatom.WINDOW):
            try:
                # Read a bounded prefix only. X11 measures the length in words.
                title = (
                    window.get_property(name, X.AnyPropertyType, 0, 24)
                    if name
                    else None
                )
                if not title:
                    title = window.get_property(Xatom.WM_NAME, X.AnyPropertyType, 0, 24)
                if not title or title.format != 8 or token not in title.value:
                    continue
                if window.get_attributes().map_state != X.IsViewable:
                    continue
                geometry = window.get_geometry()
                origin = root.translate_coords(window, 0, 0)
                if origin.same_screen and geometry.width and geometry.height:
                    return origin.x, origin.y, geometry.width, geometry.height
            except Exception:
                # A window can disappear or deny access between X requests.
                continue
    except Exception:
        # This optional local hint must never interrupt a remote session.
        return None
    return None


def overlap(region, bounds):
    """Intersection in capture-local pixels, including a window spanning screens."""
    if bounds is None:
        return None
    x, y, width, height = bounds
    x -= region["left"]
    y -= region["top"]
    left, top = max(0, x), max(0, y)
    right = min(region["width"], x + width)
    bottom = min(region["height"], y + height)
    if left >= right or top >= bottom:
        return None
    return left, top, right, bottom


def mask_viewer(surface, box):
    """Blank only the local controller's client area before encoding the frame."""
    if box is None:
        return
    left, top, right, bottom = box
    plane = surface.planes[0]
    pixels = memoryview(plane)
    row = b"\x21\x17\x10\xff" * (right - left)
    for y in range(top, bottom):
        offset = y * plane.line_size + left * 4
        pixels[offset : offset + len(row)] = row
