import datetime
import json
import math
import tempfile
import unittest
from array import array
from pathlib import Path

from youcam.core import (AudioLevel, RecordingArea, RecordingFailure, RecordingPhase, RecordingTarget,
                         RecordingTimeline, ScreenInfo, apply_gain, crop_margins, next_path)
from youcam.geometry import Rect
from youcam.preferences import Preferences


def screen(ident="A", geometry=Rect(0, 0, 1440, 900), scale=2.0, name="Panel"):
    return ScreenInfo(ident, name, geometry, geometry, scale)


class TimelineTests(unittest.TestCase):
    def test_pause_resume(self):
        t = RecordingTimeline(origin=100)
        self.assertIsNone(t.presentation_time(99))
        t.pause(101)
        self.assertIsNone(t.presentation_time(101.5))
        self.assertAlmostEqual(t.duration(110), 1)
        t.resume(106)
        self.assertAlmostEqual(t.presentation_time(106.5), 1.5)
        self.assertIsNone(t.presentation_time(102))
        t.pause(108)
        t.resume(110)
        self.assertAlmostEqual(t.presentation_time(111), 4)

    def test_pause_before_first_frame_does_not_shift_time(self):
        t = RecordingTimeline()
        self.assertIsNone(t.presentation_time(1))
        self.assertEqual(t.duration(1), 0)
        t.pause(90)
        t.resume(95)
        t.origin = 100
        self.assertAlmostEqual(t.presentation_time(101), 1)


class TargetTests(unittest.TestCase):
    def test_local_rect_on_offset_screen(self):
        display = Rect(-1920, -300, 1920, 1080)
        target = RecordingTarget.region(screen(geometry=display), Rect(-1800, -200, 640, 360))
        self.assertEqual(target.rect, Rect(120, 100, 640, 360))
        self.assertEqual(target.name, "640 × 360 on Panel")

    def test_pixel_size(self):
        self.assertEqual(RecordingTarget("A", Rect(0, 0, 501, 301), 2, "t").pixel_size, (1002, 602))
        width, height = RecordingTarget("A", Rect(0, 0, 5000, 3000), 2, "t").pixel_size
        self.assertEqual(width, 4096)
        self.assertEqual(height % 2, 0)

    def test_crop_margins_scale_to_frame_pixels(self):
        # 1707x1067 logical screen delivered as 2560x1600 pixels.
        left, top, right, bottom = crop_margins(Rect(0, 0, 1707, 1067), (1707, 1067), (2560, 1600))
        self.assertEqual((left, top, right, bottom), (0, 0, 0, 0))
        self.assertEqual(crop_margins(Rect(100, 50, 200, 100), (1000, 500), (2000, 1000)), (200, 100, 1400, 700))

    def test_crop_margins_never_exceed_frame(self):
        left, top, right, bottom = crop_margins(Rect(990, 490, 100, 100), (1000, 500), (1000, 500))
        self.assertTrue(min(left, top, right, bottom) >= 0)
        self.assertGreaterEqual(1000 - left - right, 2)
        self.assertGreaterEqual(500 - top - bottom, 2)

    def test_phase_busy(self):
        self.assertFalse(RecordingPhase.IDLE.busy)
        self.assertTrue(all(p.busy for p in RecordingPhase if p is not RecordingPhase.IDLE))


class GainTests(unittest.TestCase):
    def test_gain_changes_samples_and_meter(self):
        samples = array("f", [0, 0.1, -0.25, 0.5])
        level = apply_gain(samples, 0.5)
        for got, want in zip(samples, [0, 0.05, -0.125, 0.25]):
            self.assertAlmostEqual(got, want)
        self.assertFalse(level.clipped)
        self.assertAlmostEqual(level.peak, 0.25)

    def test_gain_clamps_and_reports_clipping(self):
        loud = array("f", [-0.8, 0.8])
        self.assertTrue(apply_gain(loud, 2).clipped)
        self.assertEqual(list(loud), [-1, 1])
        self.assertTrue(apply_gain(array("f", [1]), 0.1).clipped)

    def test_invalid_samples_become_silence(self):
        samples = array("f", [math.nan, math.inf])
        apply_gain(samples, 1)
        self.assertEqual(list(samples), [0, 0])

    def test_decibels_floor(self):
        self.assertEqual(AudioLevel().decibels, -60)
        self.assertAlmostEqual(AudioLevel(0.1).decibels, -20)


class FileNameTests(unittest.TestCase):
    def test_never_overwrites(self):
        date = datetime.datetime(2026, 9, 3, 7, 5, 9)
        with tempfile.TemporaryDirectory() as folder:
            first = next_path(Path(folder), date)
            self.assertEqual(first.name, "YouCam-Recording-03Sep-07.05.09.mov")
            first.write_bytes(b"existing")
            second = next_path(Path(folder), date)
            self.assertEqual(second.name, "YouCam-Recording-03Sep-07.05.09-2.mov")


class PreferencesTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "sub" / "settings.json"

    def test_values_survive_reload(self):
        Preferences(self.path).set("shape", "square")
        self.assertEqual(Preferences(self.path).get("shape"), "square")

    def test_recordings_go_to_the_default_folder_until_one_is_chosen(self):
        default = self.path.parent
        for saved in [None, "", 7]:
            prefs = Preferences(self.path)
            prefs.set("recordingFolder", saved)
            self.assertEqual(prefs.recording_directory(lambda: default), default)

    def test_chosen_recording_folder_is_remembered(self):
        chosen = self.path.parent / "movies"
        chosen.mkdir(parents=True)
        Preferences(self.path).set("recordingFolder", str(chosen))
        self.assertEqual(Preferences(self.path).recording_directory(self.fail), chosen)

    def test_unusable_recording_folder_is_an_error_not_a_fallback(self):
        folder = self.path.parent
        folder.mkdir(parents=True)
        (folder / "a-file").write_text("")
        locked = folder / "locked"
        locked.mkdir(mode=0o500)
        prefs = Preferences(self.path)
        for chosen in [folder / "unplugged", folder / "a-file", locked]:
            with self.subTest(chosen=chosen.name):
                prefs.set("recordingFolder", str(chosen))
                with self.assertRaisesRegex(RecordingFailure, chosen.name):
                    prefs.recording_directory(self.fail)
                self.assertEqual(prefs.get("recordingFolder"), str(chosen))
        self.assertFalse((folder / "unplugged").exists())

    def test_corrupt_file_is_ignored(self):
        self.path.parent.mkdir()
        for content in ["not json", "[1,2]"]:
            self.path.write_text(content)
            self.assertIsNone(Preferences(self.path).get("shape"))

    def test_region_is_restored_with_current_scale(self):
        target = RecordingTarget.region(screen(scale=1), Rect(10, 20, 300, 200))
        Preferences(self.path).save_area(RecordingArea.region(target))
        area = Preferences(self.path).load_area([screen(scale=1.5)])
        self.assertEqual(area.mode, "region")
        self.assertEqual(area.target.rect, target.rect)
        self.assertEqual(area.target.scale, 1.5)

    def test_missing_display_falls_back_without_erasing(self):
        prefs = Preferences(self.path)
        prefs.save_area(RecordingArea.display("A"))
        saved = self.path.read_text()
        self.assertEqual(prefs.load_area([]), RecordingArea.whole_screen())
        self.assertEqual(self.path.read_text(), saved)
        self.assertEqual(prefs.load_area([screen()]), RecordingArea.display("A"))

    def test_invalid_regions_fall_back(self):
        prefs = Preferences(self.path)
        bad = [[0, 0, 1441, 100], [0, 0, 39, 100], [-1, 0, 100, 100], [0, 0, "x", 100], [0, 0, 100]]
        for rect in bad:
            with self.subTest(rect=rect):
                prefs.set("recordingArea", {"mode": "region", "screen": "A", "rect": rect})
                self.assertEqual(prefs.load_area([screen()]), RecordingArea.whole_screen())
        for junk in ["text", {"mode": "nonsense"}, None]:
            prefs.set("recordingArea", junk)
            self.assertEqual(prefs.load_area([screen()]), RecordingArea.whole_screen())


if __name__ == "__main__":
    unittest.main()
