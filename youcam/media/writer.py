"""H.264/AAC QuickTime movie writer fed with timestamped frames and samples."""
import threading
from pathlib import Path

from ..core import SAMPLE_RATE, RecordingFailure, RecordingTimeline
from . import Gst

FRAME = 1 / 30
# Slightly under one frame, so jitter does not halve a 30 fps source.
MINIMUM_SPACING = FRAME * 0.9
KEEPALIVE_GAP = 0.25
QUEUED_FRAMES = 8


class RecordingWriter:
    """Methods may be called from capture threads and the interface thread."""

    def __init__(self):
        self._lock = threading.RLock()
        self._reset()

    def _reset(self):
        self._pipeline = None
        self._video = None
        self._audio = None
        self._path = None
        self._frame_bytes = 0
        self._accepting = False
        self._error = None
        self._timeline = RecordingTimeline()
        self._last_video = -1.0
        self._last_audio = -1.0
        self._last_image = None

    def begin(self, path, size, audio):
        width, height = size
        bitrate = min(40_000, max(4_000, width * height * 5 // 1000))   # kbit/s
        description = (
            "appsrc name=video format=time "
            f"caps=video/x-raw,format=BGRx,width={width},height={height},framerate=30/1 "
            "! videoconvert n-threads=4 ! video/x-raw,format=I420 "
            f"! x264enc bitrate={bitrate} speed-preset=veryfast tune=zerolatency key-int-max=60 "
            "! video/x-h264,profile=high ! h264parse ! queue ! mux. "
            "qtmux name=mux ! filesink name=out")
        if audio:
            description += (
                " appsrc name=audio format=time "
                f"caps=audio/x-raw,format=F32LE,rate={SAMPLE_RATE},channels=1,layout=interleaved "
                "! queue max-size-buffers=0 max-size-bytes=0 max-size-time=0 ! audioconvert "
                "! avenc_aac bitrate=96000 ! aacparse ! queue ! mux.")
        with self._lock:
            self.abort()
            try:
                pipeline = Gst.parse_launch(description)
            except Exception as error:
                raise RecordingFailure(f"The movie could not be created: {error}") from error
            pipeline.get_by_name("out").set_property("location", str(path))
            if pipeline.set_state(Gst.State.PLAYING) == Gst.StateChangeReturn.FAILURE:
                message = self._pop_error(pipeline) or "check that the folder is writable"
                pipeline.set_state(Gst.State.NULL)
                raise RecordingFailure(f"The movie could not be created: {message}")
            self._pipeline = pipeline
            self._path = Path(path)
            self._video = pipeline.get_by_name("video")
            self._audio = pipeline.get_by_name("audio")
            self._frame_bytes = width * height * 4
            self._accepting = True

    def consume_video(self, buffer, host_time):
        with self._lock:
            if not self._accepting:
                return
            if self._timeline.origin is None:
                self._timeline.origin = host_time
            time = self._timeline.presentation_time(host_time)
            if time is None:
                return
            self._last_image = buffer
            if time >= self._last_video + MINIMUM_SPACING:
                self._push_image(time)

    def keepalive(self, host_time):
        """Screens only deliver frames when something changes. Repeat the last one
        so that the muxer can keep writing the audio track."""
        with self._lock:
            if not self._accepting or self._last_image is None:
                return
            time = self._timeline.presentation_time(host_time)
            if time is not None and time >= self._last_video + KEEPALIVE_GAP:
                self._push_image(time)

    def _push_image(self, time):
        # Drop frames rather than queue without limit when the encoder is behind.
        if self._video.get_property("current-level-bytes") > QUEUED_FRAMES * self._frame_bytes:
            return
        self._push(self._video, self._last_image, time, FRAME)
        self._last_video = time

    def append_audio(self, samples, host_time):
        with self._lock:
            if not self._accepting or self._audio is None:
                return
            time = self._timeline.presentation_time(host_time)
            if time is None or time <= self._last_audio:
                return
            self._push(self._audio, Gst.Buffer.new_wrapped(samples.tobytes()), time,
                       len(samples) / SAMPLE_RATE)
            self._last_audio = time

    @staticmethod
    def _push(source, buffer, time, duration):
        flags = (Gst.BufferCopyFlags.FLAGS | Gst.BufferCopyFlags.TIMESTAMPS
                 | Gst.BufferCopyFlags.MEMORY)
        copy = buffer.copy_region(flags, 0, buffer.get_size())
        copy.pts = copy.dts = round(time * Gst.SECOND)
        copy.duration = round(duration * Gst.SECOND)
        source.emit("push-buffer", copy)

    def pause(self, time):
        with self._lock:
            if self._accepting and self._last_image is not None and self._timeline.paused_at is None:
                end = self._timeline.duration(time) - FRAME
                if end > self._last_video:
                    self._push_image(end)
            self._timeline.pause(time)

    def resume(self, time):
        with self._lock:
            self._timeline.resume(time)

    def elapsed(self, now):
        with self._lock:
            return self._timeline.duration(now)

    def error(self):
        """The first encoder or disk error, if any."""
        with self._lock:
            if self._error is None and self._pipeline is not None:
                self._error = self._pop_error(self._pipeline)
            return self._error

    @staticmethod
    def _pop_error(pipeline):
        message = pipeline.get_bus().pop_filtered(Gst.MessageType.ERROR)
        return message.parse_error()[0].message if message else None

    def finish(self, time):
        """Finalise the movie. Blocks until it is on disk; raises RecordingFailure."""
        with self._lock:
            self._accepting = False
            pipeline = self._pipeline
            if pipeline is None:
                return
            if self.error():
                message = self._error
                self.abort()
                raise RecordingFailure(f"The recording could not be saved: {message}")
            if self._last_video < 0:
                path = self._path
                self.abort()
                path.unlink(missing_ok=True)
                raise RecordingFailure("No screen frames were received. Check screen sharing and try again.")
            # Extend the last frame to the actual Stop or Pause time.
            end = max(self._last_video + FRAME, self._timeline.duration(time) - FRAME)
            self._push(self._video, self._last_image, end, FRAME)
            for source in (self._video, self._audio):
                if source is not None:
                    source.emit("end-of-stream")
        message = pipeline.get_bus().timed_pop_filtered(
            60 * Gst.SECOND, Gst.MessageType.EOS | Gst.MessageType.ERROR)
        self.abort()
        if message is None:
            raise RecordingFailure("The recording could not be saved: the encoder did not finish.")
        if message.type == Gst.MessageType.ERROR:
            raise RecordingFailure(f"The recording could not be saved: {message.parse_error()[0].message}")

    def abort(self):
        with self._lock:
            if self._pipeline is not None:
                self._pipeline.set_state(Gst.State.NULL)
            self._reset()
