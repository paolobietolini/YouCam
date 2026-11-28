import unittest
from array import array

from tests.fakes import FakeWriter, Scheduler, Streams, device
from youcam.core import RecordingFailure
from youcam.media import devices
from youcam.media.audio import AudioController
from youcam.media.camera import CameraController
from youcam.preferences import Preferences


class DeviceTests(unittest.TestCase):
    def test_choice_order_preferred_current_default_first(self):
        found = [device("a"), device("b", default=True), device("c")]
        self.assertEqual(devices.choose(found, "c", "a"), "c")
        self.assertEqual(devices.choose(found, "gone", "a"), "a")
        self.assertEqual(devices.choose(found, None, None), "b")
        self.assertEqual(devices.choose(found[2:], None, None), "c")
        self.assertIsNone(devices.choose([], "a", "b"))

    def test_identical_names_are_told_apart_by_card_name(self):
        found = [devices.from_properties("Cam (V4L2)", {"object.path": "v4l2:/dev/video0",
                                                       "api.v4l2.cap.card": "Cam: RGB"}),
                 devices.from_properties("Cam (V4L2)", {"object.path": "v4l2:/dev/video2",
                                                       "api.v4l2.cap.card": "Cam: IR"})]
        self.assertEqual([d.name for d in devices.arrange(found)], ["Cam: IR", "Cam: RGB"])
        self.assertEqual(found[0].id, "v4l2:/dev/video0")

    def test_node_name_is_the_stable_identifier(self):
        found = devices.from_properties("Mic", {"node.name": "alsa_input.x", "object.path": "p",
                                                "is-default": True})
        self.assertEqual((found.id, found.default, found.node), ("alsa_input.x", True, "alsa_input.x"))

    def test_monitors_of_outputs_are_not_microphones(self):
        monitor = devices.from_properties("Monitor of Speakers", {"device.class": "monitor"})
        self.assertEqual(devices.arrange([monitor]), [])

    def test_camera_format_prefers_720p_at_thirty_frames(self):
        formats = [("video/x-raw", 1920, 1080, 30), ("video/x-raw", 1280, 720, 10),
                   ("image/jpeg", 1280, 720, 30), ("video/x-raw", 640, 480, 30)]
        self.assertEqual(devices.choose_format(formats), ("image/jpeg", 1280, 720, 30))

    def test_camera_format_takes_smallest_when_all_are_large(self):
        formats = [("video/x-raw", 3840, 2160, 30), ("video/x-raw", 1920, 1080, 30)]
        self.assertEqual(devices.choose_format(formats), formats[1])
        self.assertIsNone(devices.choose_format([]))


class CameraTests(unittest.TestCase):
    def setUp(self):
        self.found = [device("one", "One", default=True), device("two", "Two")]
        self.streams = Streams()
        self.timers = Scheduler()
        self.prefs = Preferences()
        self.camera = CameraController(self.prefs, lambda: list(self.found), self.streams,
                                       schedule=self.timers, post=lambda f: f())

    def test_show_starts_default_camera_and_runs_on_first_frame(self):
        self.camera.show()
        self.assertEqual(self.camera.state.menu_title, "Starting One…")
        self.streams.last.on_data("frame")
        self.assertEqual(self.camera.state.kind, "running")
        self.assertIsNone(self.camera.state.message)
        self.assertEqual(self.camera.take_frame(), "frame")
        self.assertIsNone(self.camera.take_frame())

    def test_selection_is_saved_and_stale_stream_is_ignored(self):
        self.camera.show()
        old = self.streams.last
        self.camera.select("two")
        self.assertTrue(old.stopped)
        self.assertEqual(self.prefs.get("cameraID"), "two")
        old.on_error("late failure")
        old.on_data("late frame")
        self.assertEqual(self.camera.state.menu_title, "Starting Two…")

    def test_hide_releases_the_camera(self):
        self.camera.show()
        self.camera.hide()
        self.assertTrue(self.streams.last.stopped)
        self.assertEqual(self.camera.state.menu_title, "Camera paused")
        self.camera.retry()
        self.assertEqual(len(self.streams.made), 1)

    def test_no_camera_then_plugged_in(self):
        self.found.clear()
        self.camera.show()
        self.assertEqual(self.camera.state.menu_title, "No camera connected")
        self.found.append(device("one", "One"))
        self.camera.refresh()
        self.assertEqual(self.camera.state.kind, "starting")

    def test_device_refresh_does_not_restart_a_running_camera(self):
        self.camera.show()
        self.camera.refresh()
        self.assertEqual(len(self.streams.made), 1)

    def test_errors_and_retry(self):
        self.camera.show()
        self.streams.last.on_error("Device is busy")
        self.assertEqual(self.camera.state.message, ("Camera unavailable", "Device is busy"))
        self.assertTrue(self.streams.last.stopped)
        self.camera.retry()
        self.assertEqual(len(self.streams.made), 2)

    def test_permission_error_has_its_own_state(self):
        self.camera.show()
        self.streams.last.on_error("Could not open device: Permission denied")
        self.assertEqual(self.camera.state.kind, "permissionDenied")

    def test_camera_that_never_delivers_times_out(self):
        self.camera.show()
        self.timers.run()
        self.assertEqual(self.camera.state.kind, "failed")

    def test_timeout_is_ignored_once_running(self):
        self.camera.show()
        self.streams.last.on_data("frame")
        self.timers.run()
        self.assertEqual(self.camera.state.kind, "running")


class AudioTests(unittest.TestCase):
    def setUp(self):
        self.found = [device("mic", "Desk Mic", default=True), device("usb", "USB Mic")]
        self.streams = Streams()
        self.prefs = Preferences()
        self.writer = FakeWriter()
        self.audio = self.make()

    def make(self, **kwargs):
        return AudioController(self.prefs, lambda: list(self.found), self.writer, self.streams, **kwargs)

    def test_default_device_without_opening_it(self):
        self.assertEqual((self.audio.selected_id, self.audio.name), ("mic", "Desk Mic"))
        self.assertEqual(self.streams.made, [])

    def test_acquire_and_release_by_reason(self):
        self.audio.acquire("panel")
        self.audio.acquire("recording")
        self.assertEqual(len(self.streams.made), 1)
        self.audio.release("panel")
        self.assertFalse(self.streams.last.stopped)
        self.audio.release("recording")
        self.assertTrue(self.streams.last.stopped)
        self.assertEqual(self.audio.status, "Microphone idle")

    def test_samples_are_gained_metered_and_recorded(self):
        self.audio.set_gain(-6.0206)
        self.audio.acquire("recording")
        self.streams.last.on_data(array("f", [0.5]), 12.0)
        samples, time = self.writer.audio[0]
        self.assertAlmostEqual(samples[0], 0.25, places=4)
        self.assertEqual(time, 12.0)
        self.assertAlmostEqual(self.audio.level.peak, 0.25, places=4)

    def test_gain_is_limited_and_saved(self):
        self.audio.set_gain(99)
        self.assertEqual(self.audio.gain_db, 12)
        self.audio.set_gain(-99)
        self.assertEqual(self.prefs.get("audioGainDB"), -36)
        self.assertEqual(self.make().gain_db, -36)

    def test_no_audio_is_persisted_and_opens_nothing(self):
        self.audio.select("none")
        self.audio.acquire("recording")
        self.assertFalse(self.audio.has_audio)
        self.assertEqual((self.prefs.get("audioID"), self.audio.name), ("none", "No Audio"))
        self.assertEqual(self.streams.made, [])

    def test_selecting_while_monitoring_switches_stream(self):
        self.audio.monitor("panel", True)
        old = self.streams.last
        self.audio.select("usb")
        self.assertTrue(old.stopped)
        self.assertEqual(self.streams.last.device.id, "usb")
        old.on_data(array("f", [1.0]), 1.0)
        self.assertEqual(self.writer.audio, [])

    def test_start_failure_raises_and_monitoring_only_reports(self):
        self.streams.fail = "The microphone could not start."
        with self.assertRaises(RecordingFailure):
            self.audio.acquire("recording")
        self.audio.release("recording")
        self.audio.monitor("panel", True)
        self.assertEqual(self.audio.status, "The microphone could not start.")

    def test_disconnect_stops_and_notifies_then_recovers(self):
        lost = []
        self.audio.on_device_lost = lambda: lost.append(True)
        self.audio.monitor("panel", True)
        removed = self.found.pop(0)
        self.audio.refresh()
        self.assertEqual((self.audio.status, lost), ("Microphone disconnected", [True]))
        self.assertTrue(self.streams.last.stopped)
        with self.assertRaisesRegex(RecordingFailure, "disconnected"):
            self.audio.acquire("recording")
        self.audio.release("recording")
        self.found.append(removed)
        self.audio.refresh()
        self.assertEqual(self.audio.status, "Desk Mic")
        self.assertFalse(self.streams.last.stopped)

    def test_stream_error_reports_failure(self):
        failures = []
        self.audio.on_failure = failures.append
        self.audio.acquire("recording")
        self.streams.last.on_error("broken")
        self.assertEqual((failures, self.audio.status), (["broken"], "broken"))


if __name__ == "__main__":
    unittest.main()
