import math
import unittest

from youcam import geometry
from youcam.geometry import CameraShape, Corner, Rect


class OverlayGeometryTests(unittest.TestCase):
    screen = Rect(0, 25, 1440, 850)

    def test_every_shape_keeps_ratio_limits_and_stays_on_screen(self):
        for shape in CameraShape:
            with self.subTest(shape=shape):
                first = geometry.initial(280, shape, self.screen)
                self.assertAlmostEqual(first.width / first.height, shape.aspect_ratio)
                self.assertTrue(self.screen.contains(first))
                bigger = geometry.resized(first, 400, shape, self.screen)
                self.assertTrue(self.screen.contains(bigger))
                self.assertAlmostEqual(bigger.width, 400)
                largest = geometry.resized(first, 10_000, shape, self.screen)
                self.assertTrue(self.screen.contains(largest))
                self.assertLessEqual(largest.width, geometry.MAXIMUM_WIDTH)
                self.assertAlmostEqual(geometry.size(-50, shape, self.screen)[0], geometry.MINIMUM_WIDTH)
                self.assertTrue(all(map(math.isfinite, geometry.size(math.nan, shape, self.screen))))

    def test_initial_position_is_bottom_right(self):
        frame = geometry.initial(280, CameraShape.CIRCLE, self.screen)
        self.assertEqual((frame.right, frame.bottom), (self.screen.right - 32, self.screen.bottom - 32))

    def test_offscreen_position_is_constrained_to_remaining_display(self):
        display = Rect(-1920, -400, 1920, 1050)
        recovered = geometry.resized(Rect(50, 1800, 280, 280), 280, CameraShape.CIRCLE, display)
        self.assertTrue(display.contains(recovered))

    def test_small_display_beats_minimum_size(self):
        tiny = Rect(0, 0, 90, 80)
        self.assertTrue(tiny.contains(geometry.initial(280, CameraShape.CIRCLE, tiny)))

    def test_shape_change_keeps_top_left_corner(self):
        frame = geometry.resized(Rect(100, 300, 280, 280), 280, CameraShape.RECTANGLE, self.screen)
        self.assertEqual((frame.x, frame.y), (100, 300))

    def test_restored_uses_screen_with_most_overlap(self):
        left, right = Rect(0, 0, 1000, 800), Rect(1000, 0, 1000, 800)
        frame = geometry.restored((950, 100), 280, CameraShape.CIRCLE, [left, right], left)
        self.assertTrue(right.contains(frame))

    def test_restored_falls_back_when_saved_position_is_unusable(self):
        screen = Rect(0, 0, 1000, 800)
        expected = geometry.initial(280, CameraShape.CIRCLE, screen)
        for origin in [None, (1_000_000, 1_000_000), (math.nan, 0), ("a", 0)]:
            with self.subTest(origin=origin):
                self.assertEqual(geometry.restored(origin, 280, CameraShape.CIRCLE, [screen], screen), expected)


class CornerTests(unittest.TestCase):
    # corner, destination, expected rectangle, opposite corner (top-left origin)
    cases = [
        (Corner.TOP_LEFT, (80, 90), Rect(80, 90, 340, 210), Corner.BOTTOM_RIGHT),
        (Corner.TOP_RIGHT, (500, 90), Rect(100, 90, 400, 210), Corner.BOTTOM_LEFT),
        (Corner.BOTTOM_LEFT, (80, 350), Rect(80, 120, 340, 230), Corner.TOP_RIGHT),
        (Corner.BOTTOM_RIGHT, (500, 350), Rect(100, 120, 400, 230), Corner.TOP_LEFT),
    ]

    def test_resizing_from_each_corner_on_offset_displays(self):
        for ox, oy in [(0, 0), (-1920, -400), (200, 1080)]:
            display = Rect(ox, oy, 1440, 900)
            rect = Rect(ox + 100, oy + 120, 320, 180)
            for corner, (dx, dy), expected, opposite in self.cases:
                with self.subTest(corner=corner, origin=(ox, oy)):
                    point = (ox + dx, oy + dy)
                    self.assertEqual(corner.resized(rect, point, display, 2), expected.translated(ox, oy))
                    anchor = opposite.point(rect)
                    here = corner.point(rect)
                    outward = (here[0] + (-10_000 if here[0] < anchor[0] else 10_000),
                               here[1] + (-10_000 if here[1] < anchor[1] else 10_000))
                    grown = corner.resized(rect, outward, display, 1)
                    self.assertTrue(display.contains(grown))
                    self.assertEqual(opposite.point(grown), anchor)
                    crossing = (anchor[0] + (100 if here[0] < anchor[0] else -100),
                                anchor[1] + (100 if here[1] < anchor[1] else -100))
                    small = corner.resized(rect, crossing, display, 2)
                    self.assertEqual((small.width, small.height), (40, 40))
                    self.assertEqual(opposite.point(small), anchor)
                    aligned = corner.resized(rect, (point[0] + 0.26, point[1] + 0.26), display, 2)
                    self.assertEqual(corner.point(aligned), (point[0] + 0.5, point[1] + 0.5))


if __name__ == "__main__":
    unittest.main()
