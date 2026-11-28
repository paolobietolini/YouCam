"""The real controller, writer and pipelines together, with synthetic screen and microphone."""
import tempfile
import time
import unittest
from pathlib import Path

from gi.repository import GLib

from tests.fakes import device
from tests.media_helpers import Gst, decode_video, probe
from youcam.core import RecordingPhase as Phase, RecordingTarget
from youcam.geometry import Rect
from youcam.media.audio import AudioController
from youcam.media.screen import CropPipeline
from youcam.media.stream import Stream
from youcam.media.writer import RecordingWriter
from youcam.preferences import Preferences
from youcam.recorder import RecordingController


def run_for(seconds, tick=lambda: None, until=lambda: False):
    end = time.monotonic() + seconds
    due = 0
    while time.monotonic() < end and not until():
        GLib.MainContext.default().iteration(False)
        if time.monotonic() > due:
            tick()
            due = time.monotonic() + 0.25
        time.sleep(0.002)


def microphone(_, on_samples, on_error):
    from array import array
    source = Gst.ElementFactory.make("audiotestsrc")
    source.set_property("is-live", True)
    source.set_property("volume", 0.2)

    def sample(buffer, caps, when):
        samples = array("f")
        samples.frombytes(buffer.extract_dup(0, buffer.get_size()))
        on_samples(samples, when)

    return Stream(source, "audioconvert ! audio/x-raw,format=F32LE,rate=48000,channels=1", sample, on_error)


class SyntheticScreen:
    def __init__(self, target, source):
        self.output_size = None
        self._pipeline = CropPipeline(source, target, (target.rect.width, target.rect.height))

    def open(self, on_ready, on_error):
        def ready(size):
            self.output_size = size
            GLib.idle_add(lambda: on_ready() and False)
        self._pipeline.start(ready, on_error)

    def start(self, on_frame, on_error):
        self._pipeline.deliver(on_frame)

    def close(self):
        self._pipeline.stop()


class EndToEndTests(unittest.TestCase):
    def record(self, source, seconds=1.0, pause=1.0):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        writer = RecordingWriter()
        audio = AudioController(Preferences(), lambda: [device("mic")], writer, microphone)
        recorder = RecordingController(writer, audio,
                                       lambda target: SyntheticScreen(target, source),
                                       lambda: Path(folder.name))
        errors = []
        recorder.on_error = errors.append
        recorder.start(RecordingTarget("A", Rect(0, 0, 640, 360), 1, "A"))
        run_for(5, until=lambda: recorder.phase is Phase.RECORDING)
        self.assertEqual((recorder.phase, errors), (Phase.RECORDING, []))
        run_for(seconds, recorder.tick)
        recorder.toggle_pause()
        run_for(pause, recorder.tick)
        recorder.toggle_pause()
        run_for(seconds, recorder.tick)
        done = []
        recorder.stop(lambda: done.append(True))
        run_for(20, until=lambda: done)
        self.assertEqual((done, errors), ([True], []))
        return recorder.last_path

    def check(self, path, expected):
        duration, streams = probe(path)
        self.assertAlmostEqual(duration, expected, delta=0.25)
        self.assertAlmostEqual(float(streams["audio"]["duration"]), expected, delta=0.35)
        return streams

    def test_moving_screen(self):
        path = self.record("videotestsrc is-live=true pattern=ball "
                           "! capsfilter caps=video/x-raw,width=640,height=360,framerate=30/1")
        self.check(path, 2)
        self.assertGreater(len(decode_video(path)), 45)

    def test_static_screen(self):
        # One frame, then silence, like an unchanging screen.
        path = self.record("videotestsrc is-live=true pattern=smpte "
                           "! capsfilter caps=video/x-raw,width=640,height=360,framerate=1/100")
        self.check(path, 2)


if __name__ == "__main__":
    unittest.main()
