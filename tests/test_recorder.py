import tempfile
import unittest
from pathlib import Path

from tests.fakes import FakeWriter, Streams, device
from youcam.core import RecordingFailure, RecordingPhase as Phase, RecordingTarget
from youcam.geometry import Rect
from youcam.media.audio import AudioController
from youcam.preferences import Preferences
from youcam.recorder import RecordingController


class FakeCapture:
    def __init__(self, target):
        self.target = target
        self.closed = False
        self.fail_start = None
        self.on_frame = None
        self.output_size = (640, 360)

    def open(self, on_ready, on_error):
        self.ready, self.failed = on_ready, on_error

    def start(self, on_frame, on_error):
        if self.fail_start:
            raise RecordingFailure(self.fail_start)
        self.on_frame, self.lost = on_frame, on_error

    def close(self):
        self.closed = True


class RecorderTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.now = 100.0
        self.writer = FakeWriter()
        self.streams = Streams()
        self.audio = AudioController(Preferences(), lambda: [device("mic")], self.writer, self.streams)
        self.captures = []
        self.jobs = []
        self.errors = []
        self.recorder = RecordingController(
            self.writer, self.audio, self.make_capture, lambda: self.folder,
            clock=lambda: self.now, background=lambda work, done: self.jobs.append((work, done)))
        self.recorder.on_error = self.errors.append
        self.target = RecordingTarget("A", Rect(0, 0, 320, 180), 1, "A")

    def make_capture(self, target):
        self.captures.append(FakeCapture(target))
        return self.captures[-1]

    def finish_jobs(self):
        for work, done in self.jobs:
            try:
                work()
            except RecordingFailure as error:
                done(error)
            else:
                done(None)
        self.jobs.clear()

    def running(self):
        self.recorder.start(self.target)
        self.captures[-1].ready()

    def test_start_record_pause_resume_stop(self):
        self.assertEqual(self.recorder.status, "Ready to record")
        self.recorder.start(self.target)
        self.assertEqual((self.recorder.phase, self.recorder.status), (Phase.STARTING, "Starting recording…"))
        self.captures[0].ready()
        self.assertEqual(self.recorder.phase, Phase.RECORDING)
        self.assertEqual(self.writer.calls[0], ("begin", (640, 360), True))
        self.captures[0].on_frame("buffer", 100.5)
        self.recorder.tick()
        self.assertEqual(self.recorder.status, "Recording · 01:02:05")
        self.assertIn(("keepalive", 100.0), self.writer.calls)
        self.now = 101
        self.recorder.toggle_pause()
        self.assertEqual(self.recorder.status, "Paused · 01:02:05")
        self.now = 102
        self.recorder.toggle_pause()
        self.now = 103
        done = []
        self.recorder.stop(lambda: done.append(True))
        self.assertEqual((self.recorder.phase, self.recorder.status), (Phase.FINISHING, "Saving recording…"))
        self.assertTrue(self.captures[0].closed)
        self.recorder.stop(lambda: done.append(True))
        self.assertEqual(done, [])
        self.finish_jobs()
        self.assertEqual(done, [True, True])
        self.assertEqual(self.recorder.phase, Phase.IDLE)
        self.assertEqual(self.recorder.status, f"Saved to {self.folder.name}")
        self.assertTrue(self.recorder.last_path.exists())
        self.assertTrue(self.streams.last.stopped)
        self.assertEqual([c for c in self.writer.calls if c[0] in ("pause", "resume", "finish")],
                         [("pause", 101), ("resume", 102), ("pause", 103), ("finish", 103)])

    def test_only_one_recording_at_a_time_and_pause_needs_recording(self):
        self.recorder.toggle_pause()
        self.assertEqual(self.recorder.phase, Phase.IDLE)
        self.recorder.start(self.target)
        self.recorder.start(self.target)
        self.assertEqual(len(self.captures), 1)

    def test_cancel_while_waiting_for_screen_permission(self):
        self.recorder.start(self.target)
        done = []
        self.recorder.stop(lambda: done.append(True))
        self.assertEqual((self.recorder.phase, done), (Phase.IDLE, [True]))
        self.assertTrue(self.captures[0].closed)
        self.captures[0].ready()
        self.assertEqual((self.recorder.phase, self.errors, self.writer.calls), (Phase.IDLE, [], []))

    def test_unusable_folder_is_reported_before_asking_to_share_the_screen(self):
        def missing():
            raise RecordingFailure("The folder is not available.")
        self.recorder._directory = missing
        self.recorder.start(self.target)
        self.assertEqual((self.recorder.phase, self.errors, self.captures),
                         (Phase.IDLE, ["The folder is not available."], []))
        self.assertEqual(self.streams.made, [])

    def test_user_declining_to_share_is_silent(self):
        self.recorder.start(self.target)
        self.captures[0].failed(None)
        self.assertEqual((self.recorder.phase, self.errors, self.recorder.status),
                         (Phase.IDLE, [], "Ready to record"))

    def test_screen_failure_is_reported(self):
        self.recorder.start(self.target)
        self.captures[0].failed("No portal")
        self.assertEqual((self.errors, self.recorder.status), (["No portal"], "Recording stopped"))

    def test_failed_start_removes_the_partial_file(self):
        self.recorder.start(self.target)
        self.captures[0].fail_start = "No stream"
        self.captures[0].ready()
        self.assertEqual((self.recorder.phase, self.errors), (Phase.IDLE, ["No stream"]))
        self.assertEqual(list(self.folder.iterdir()), [])
        self.assertTrue(self.streams.last.stopped)

    def test_microphone_failure_during_start(self):
        self.streams.fail = "No microphone"
        self.recorder.start(self.target)
        self.captures[0].ready()
        self.assertEqual((self.recorder.phase, self.errors), (Phase.IDLE, ["No microphone"]))
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_losing_the_screen_stops_and_saves(self):
        self.running()
        self.captures[0].lost("Screen sharing was stopped.")
        self.finish_jobs()
        self.assertEqual((self.recorder.phase, self.errors), (Phase.IDLE, ["Screen sharing was stopped."]))
        self.assertIsNotNone(self.recorder.last_path)

    def test_losing_the_microphone_stops_and_saves(self):
        self.running()
        self.audio.on_device_lost()
        self.finish_jobs()
        self.assertEqual(self.recorder.phase, Phase.IDLE)
        self.assertIn("microphone was disconnected", self.errors[0])

    def test_encoder_error_is_noticed_on_tick(self):
        self.running()
        self.writer.problem = "Disk full"
        self.writer.fail_finish = "Disk full"
        self.recorder.tick()
        self.finish_jobs()
        self.assertEqual((self.errors, self.recorder.last_path), (["Disk full"], None))

    def test_failure_to_save_is_reported(self):
        self.running()
        self.writer.fail_finish = "Could not save"
        self.recorder.stop()
        self.finish_jobs()
        self.assertEqual(self.errors, ["Could not save"])
        self.assertEqual(self.recorder.status, "Recording stopped")


if __name__ == "__main__":
    unittest.main()
