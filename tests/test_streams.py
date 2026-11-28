import time
import unittest

from tests.media_helpers import Gst
from youcam.core import RecordingTarget, ScreenInfo
from youcam.geometry import Rect
from youcam.media import camera
from youcam.media import screen as screencast
from youcam.media.stream import Stream


def wait_for(condition, seconds=5):
    from gi.repository import GLib
    end = time.monotonic() + seconds
    while not condition() and time.monotonic() < end:
        GLib.MainContext.default().iteration(False)
        time.sleep(0.005)
    return condition()


class StreamTests(unittest.TestCase):
    def test_samples_carry_host_clock_time(self):
        got = []
        stream = Stream(Gst.ElementFactory.make("audiotestsrc"), "audioconvert",
                        lambda buffer, caps, when: got.append((when, time.monotonic())), lambda m: None)
        stream.element.set_property("is-live", True)
        stream.start()
        self.addCleanup(stream.stop)
        self.assertTrue(wait_for(lambda: len(got) > 5))
        for when, arrived in got:
            self.assertLess(abs(arrived - when), 0.5)

    def test_errors_reach_the_main_loop(self):
        source = Gst.ElementFactory.make("v4l2src")
        source.set_property("device", "/nonexistent-video")
        errors = []
        stream = Stream(source, "videoconvert", lambda *a: None, errors.append)
        self.addCleanup(stream.stop)
        try:
            stream.start()
        except Exception as error:
            errors.append(str(error))
        self.assertTrue(wait_for(lambda: errors))


class CameraPipelineTests(unittest.TestCase):
    def test_decoding_description_is_valid_for_every_format(self):
        for chosen in [("image/jpeg", 1280, 720, 30.0), ("video/x-raw", 640, 360, 30.0),
                       ("video/x-h264", 640, 360, 30.0), None]:
            with self.subTest(chosen=chosen):
                # Used in front of an element, as Stream does.
                Gst.parse_bin_from_description(f"{camera.description(chosen)} ! fakesink", True)

    def test_jpeg_camera_delivers_bgrx_frames(self):
        encoder = Gst.parse_bin_from_description(
            "videotestsrc is-live=true ! capsfilter caps=video/x-raw,width=64,height=48 ! jpegenc", True)
        got = []
        stream = Stream(encoder, camera.description(("image/jpeg", 64, 48, 30.0)),
                        lambda buffer, caps, when: got.append(buffer.get_size()), self.fail)
        stream.start(timeout=0)
        self.addCleanup(stream.stop)
        self.assertTrue(wait_for(lambda: got))
        self.assertEqual(got[0], 64 * 48 * 4)


class ScreenCropTests(unittest.TestCase):
    # A 640x360 pixel frame shown as a 320x180 screen; the area is inside the last (blue) bar.
    source = ("videotestsrc is-live=true pattern=smpte "
              "! capsfilter caps=video/x-raw,width=640,height=360,framerate=30/1")
    target = RecordingTarget("A", Rect(286, 20, 30, 60), 1, "t")

    def start(self, source):
        sizes = []
        capture = screencast.CropPipeline(source, self.target, (320, 180))
        capture.start(sizes.append, self.fail)
        self.addCleanup(capture.stop)
        self.assertTrue(wait_for(lambda: sizes))
        return capture, sizes

    def test_movie_size_follows_captured_pixels_not_the_window_system_scale(self):
        _, sizes = self.start(self.source)
        self.assertEqual(sizes, [(60, 120)])

    def test_region_is_cropped(self):
        capture, sizes = self.start(self.source)
        got = []
        capture.deliver(lambda buffer, when: got.append(buffer))
        self.assertTrue(wait_for(lambda: got))
        width, height = sizes[0]
        self.assertEqual(got[0].get_size(), width * height * 4)
        offset = (height // 2) * width * 4 + (width // 2) * 4
        blue, green, red = got[0].extract_dup(offset, 3)
        self.assertGreater(blue, 150)
        self.assertLess(max(green, red), 60)

    def test_only_frame_of_a_static_screen_is_not_lost(self):
        capture, _ = self.start("videotestsrc num-buffers=1 pattern=smpte "
                                "! capsfilter caps=video/x-raw,width=640,height=360")
        time.sleep(0.2)
        got = []
        before = time.monotonic()
        capture.deliver(lambda buffer, when: got.append(when))
        self.assertEqual(len(got), 1)
        self.assertGreaterEqual(got[0], before)


class StreamChoiceTests(unittest.TestCase):
    screens = [ScreenInfo("A", "Left", Rect(0, 0, 1920, 1080), Rect(0, 0, 1920, 1080), 1),
               ScreenInfo("B", "Right", Rect(1920, 0, 1920, 1080), Rect(1920, 0, 1920, 1080), 1)]

    def test_matching_screen_is_accepted(self):
        props = {"position": (1920, 0), "size": (1920, 1080)}
        self.assertIsNone(screencast.mismatch(self.screens[1], self.screens, props))

    def test_other_screen_is_rejected(self):
        props = {"position": (0, 0), "size": (1920, 1080)}
        self.assertIn("Right", screencast.mismatch(self.screens[1], self.screens, props))

    def test_single_screen_or_missing_properties_are_accepted(self):
        self.assertIsNone(screencast.mismatch(self.screens[0], self.screens[:1], {"position": (5, 5)}))
        self.assertIsNone(screencast.mismatch(self.screens[1], self.screens, {}))


if __name__ == "__main__":
    unittest.main()
