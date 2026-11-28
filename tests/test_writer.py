import tempfile
import time
import unittest
from pathlib import Path

from tests.media_helpers import HEIGHT, WIDTH, decode_video, frame, probe, tone
from youcam.core import RecordingFailure
from youcam.media.writer import RecordingWriter


class WriterTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.movie = RecordingWriter()
        self.addCleanup(self.movie.abort)

    def test_pause_and_resume_produce_a_gapless_movie(self):
        path = self.folder / "pause resume.mov"
        self.movie.begin(path, (WIDTH, HEIGHT), audio=True)
        for index in range(90):
            now = 100 + index / 30
            if index == 30:
                self.movie.pause(101)
            if index == 60:
                self.movie.resume(102)
            paused = 30 <= index < 60
            self.movie.consume_video(frame(red=255 if paused else 0, green=200 if index < 30 else 0,
                                           blue=200 if index >= 60 else 0), now)
            self.movie.append_audio(tone(index), now)
            time.sleep(0.005)
        self.movie.finish(103)

        duration, streams = probe(path)
        self.assertAlmostEqual(duration, 2, delta=0.08)
        self.assertEqual(streams["video"]["codec_name"], "h264")
        self.assertEqual(streams["audio"]["codec_name"], "aac")
        self.assertEqual((streams["audio"]["sample_rate"], streams["audio"]["channels"]), ("48000", 1))
        self.assertTrue(1.8 < float(streams["audio"]["duration"]) < 2.15, streams["audio"]["duration"])
        frames = decode_video(path)
        self.assertGreaterEqual(len(frames), 20)
        times = [pts for pts, _ in frames]
        self.assertEqual(times, sorted(set(times)))
        self.assertTrue(all(pixel[2] < 100 for _, pixel in frames), "a paused (red) frame was encoded")

    def test_static_screen_lasts_until_stop_and_silent_movie_has_no_audio(self):
        path = self.folder / "static.mov"
        self.movie.begin(path, (WIDTH, HEIGHT), audio=False)
        self.movie.consume_video(frame(green=200), 200)
        self.movie.finish(202.5)
        duration, streams = probe(path)
        self.assertAlmostEqual(duration, 2.5, delta=0.05)
        self.assertNotIn("audio", streams)

    def test_static_screen_with_audio_keeps_both_tracks(self):
        path = self.folder / "static-audio.mov"
        self.movie.begin(path, (WIDTH, HEIGHT), audio=True)
        self.movie.consume_video(frame(green=200), 300)
        for index in range(90):
            now = 300 + index / 30
            self.movie.append_audio(tone(index), now)
            if index % 8 == 7:
                self.movie.keepalive(now)
            time.sleep(0.003)
        self.movie.finish(303)
        duration, streams = probe(path)
        self.assertAlmostEqual(duration, 3, delta=0.08)
        self.assertAlmostEqual(float(streams["audio"]["duration"]), 3, delta=0.15)

    def test_input_above_thirty_frames_per_second_is_thinned(self):
        path = self.folder / "fast.mov"
        self.movie.begin(path, (WIDTH, HEIGHT), audio=False)
        for index in range(120):
            self.movie.consume_video(frame(blue=index), 10 + index / 120)
            time.sleep(0.002)
        self.movie.finish(11)
        self.assertLessEqual(len(decode_video(path)), 32)

    def test_no_frames_is_an_error_and_leaves_no_file(self):
        path = self.folder / "empty.mov"
        self.movie.begin(path, (WIDTH, HEIGHT), audio=True)
        with self.assertRaisesRegex(RecordingFailure, "No screen frames"):
            self.movie.finish(5)
        self.assertFalse(path.exists())

    def test_unwritable_destination_is_reported(self):
        with self.assertRaises(RecordingFailure):
            self.movie.begin(self.folder / "missing" / "x.mov", (WIDTH, HEIGHT), audio=False)

    def test_writer_can_be_reused(self):
        for name in ("one.mov", "two.mov"):
            self.movie.begin(self.folder / name, (WIDTH, HEIGHT), audio=False)
            self.movie.consume_video(frame(), 1)
            self.movie.finish(2)
            self.assertAlmostEqual(probe(self.folder / name)[0], 1, delta=0.05)

    def test_calls_without_a_movie_are_ignored(self):
        self.movie.consume_video(frame(), 1)
        self.movie.append_audio(tone(0), 1)
        self.movie.keepalive(1)
        self.assertIsNone(self.movie.error())
        self.assertEqual(self.movie.elapsed(5), 0)
        self.movie.finish(2)


if __name__ == "__main__":
    unittest.main()
