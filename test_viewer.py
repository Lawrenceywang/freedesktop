"""No display connection. All X resources in these tests are local stubs."""

from types import SimpleNamespace as Attr
import unittest
from unittest.mock import Mock

from Xlib import X, Xatom

from desktop.viewer import viewer_bounds, overlap, mask_viewer


class ViewerBoundsTest(unittest.TestCase):
    marker = "[FD-1234567890abcdef]"

    def setUp(self):
        self.device = Mock()
        self.root = self.device.root
        self.display = self.device.d
        self.display.get_atom.side_effect = lambda name, **_: name
        self.window = Mock(id=42)
        self.window.get_attributes.return_value = Attr(map_state=X.IsViewable)
        self.window.get_geometry.return_value = Attr(width=1440, height=900)
        self.root.translate_coords.return_value = Attr(same_screen=True, x=11, y=15)
        self.title = Attr(
            format=8, value=f"freedesktop {self.marker} · 远程桌面".encode()
        )
        self.window.get_property.return_value = self.title
        self.display.create_resource_object.return_value = self.window
        self.root.get_property.return_value = Attr(format=32, value=[42])

    def test_active_and_movement(self):
        self.assertEqual(viewer_bounds(self.device, self.marker), (11, 15, 1440, 900))
        self.root.translate_coords.assert_called_once_with(self.window, 0, 0)
        self.root.get_property.assert_called_once()
        self.root.translate_coords.return_value.x = -250
        self.assertEqual(viewer_bounds(self.device, self.marker), (-250, 15, 1440, 900))

    def test_stacking_with_disappearing_window(self):
        closed = Mock()
        closed.get_property.side_effect = OSError()
        self.root.get_property.side_effect = [
            Attr(format=32, value=[9]),
            Attr(format=32, value=[42, 9]),
        ]
        self.display.create_resource_object.side_effect = [closed, self.window]
        self.assertEqual(viewer_bounds(self.device, self.marker), (11, 15, 1440, 900))
        self.root.query_tree.assert_not_called()

    def test_bare_x_server_and_hidden_window(self):
        self.display.get_atom.return_value = X.NONE
        self.display.get_atom.side_effect = None
        self.root.query_tree.return_value = Attr(children=[self.window])
        self.assertEqual(viewer_bounds(self.device, self.marker), (11, 15, 1440, 900))
        self.window.get_property.assert_called_once_with(
            Xatom.WM_NAME, X.AnyPropertyType, 0, 24
        )
        self.window.get_attributes.return_value.map_state = X.IsUnmapped
        self.assertIsNone(viewer_bounds(self.device, self.marker))

    def test_mask_is_clipped_to_capture_and_preserves_stride(self):
        import av

        surface = av.VideoFrame(162, 100, "bgra")
        plane = surface.planes[0]
        plane.update(b"\xff" * plane.buffer_size)
        region = {"left": 1920, "top": 100, "width": 162, "height": 100}
        self.assertIsNone(overlap(region, (0, 0, 1920, 1080)))
        box = overlap(region, (1900, 110, 80, 150))
        self.assertEqual(box, (0, 10, 60, 100))
        mask_viewer(surface, box)

        def pixel(x, y):
            return memoryview(plane)[y * plane.line_size + x * 4]

        self.assertEqual(pixel(0, 9), 255)
        self.assertEqual(pixel(60, 10), 255)
        self.assertEqual(pixel(161, 99), 255)
        self.assertLess(pixel(59, 99), 50)

    def test_invalid_and_other_sessions(self):
        for marker in (
            None,
            "",
            self.marker[1:],
            self.marker.lower(),
            "[FD-123x567890abcdef]",
        ):
            self.assertIsNone(viewer_bounds(self.device, marker))
        self.root.get_property.assert_not_called()
        self.assertIsNone(viewer_bounds(self.device, "[FD-1234567890abcdeF]"))
        self.window.get_geometry.assert_not_called()
        self.assertIsNone(viewer_bounds(Mock(), self.marker))


if __name__ == "__main__":
    unittest.main()
