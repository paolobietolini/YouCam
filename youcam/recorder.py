"""The recording state machine."""
import datetime
import threading
import time

from .core import RecordingPhase as Phase, next_path


def run_in_background(work, done):
    """Run work() off the interface thread, then done(error) on the main loop."""
    from gi.repository import GLib

    def run():
        failure = None
        try:
            work()
        except Exception as error:
            failure = error
        GLib.idle_add(lambda: (done(failure), False)[1])

    threading.Thread(target=run, daemon=True).start()


class RecordingController:
    def __init__(self, writer, audio, capture_factory, directory,
                 clock=time.monotonic, background=run_in_background):
        self._writer = writer
        self._audio = audio
        self._capture_factory = capture_factory
        self._directory = directory
        self._clock = clock
        self._background = background
        self._capture = None
        self._generation = 0
        self._path = None
        self._waiters = []
        self.phase = Phase.IDLE
        self.target = None
        self.elapsed = 0.0
        self.last_path = None
        self.last_error = None
        self.on_change = lambda: None
        self.on_error = lambda message: None
        audio.on_failure = self.failed
        audio.on_device_lost = self._microphone_lost

    def _microphone_lost(self):
        if self.phase.busy:
            self.failed("The microphone was disconnected. The recording has been stopped to preserve your movie.")

    @property
    def time_label(self):
        seconds = max(0, int(self.elapsed))
        return f"{seconds // 3600:02d}:{seconds // 60 % 60:02d}:{seconds % 60:02d}"

    @property
    def status(self):
        if self.phase is Phase.IDLE:
            if self.last_error is not None:
                return "Recording stopped"
            if self.last_path is None:
                return "Ready to record"
            return f"Saved to {self.last_path.parent.name or self.last_path.parent}"
        return {Phase.STARTING: "Starting recording…", Phase.FINISHING: "Saving recording…",
                Phase.RECORDING: f"Recording · {self.time_label}",
                Phase.PAUSED: f"Paused · {self.time_label}"}[self.phase]

    def start(self, target):
        if self.phase is not Phase.IDLE:
            return
        self.phase = Phase.STARTING
        self.target = target
        self.elapsed = 0.0
        self.last_error = None
        self._generation += 1
        request = self._generation
        self.on_change()

        def ready():
            if request == self._generation:
                self._begin(target)

        def failed(message):
            # message is None when the user declined to share the screen.
            if request == self._generation:
                self._abandon(message)

        try:
            self._directory()           # fail before asking to share the screen
            self._capture = self._capture_factory(target)
            self._capture.open(ready, failed)
        except Exception as error:
            self._abandon(str(error))

    def _begin(self, target):
        try:
            self._audio.acquire("recording")
            path = next_path(self._directory(), datetime.datetime.now())
            self._writer.begin(path, self._capture.output_size, self._audio.has_audio)
            self._path = path
            request = self._generation

            def lost(message):
                if request == self._generation:
                    self.failed(message)

            self._capture.start(self._writer.consume_video, lost)
        except Exception as error:
            self._abandon(str(error))
            return
        self.phase = Phase.RECORDING
        self.on_change()

    def _abandon(self, message):
        """Give up while starting: this is not a successful recording."""
        self._generation += 1
        self._close_capture()
        if self._path is not None:
            self._writer.abort()
            self._path.unlink(missing_ok=True)
            self._path = None
        self._audio.release("recording")
        self.last_error = message
        self._complete()
        if message is not None:
            self.on_error(message)

    def _close_capture(self):
        if self._capture is not None:
            self._capture.close()
            self._capture = None

    def tick(self):
        """Call a few times a second while the application runs."""
        if self.phase not in (Phase.RECORDING, Phase.PAUSED):
            return
        now = self._clock()
        self._writer.keepalive(now)
        self.elapsed = self._writer.elapsed(now)
        problem = self._writer.error()
        if problem:
            self.failed(problem)
        else:
            self.on_change()

    def toggle_pause(self):
        if self.phase is Phase.RECORDING:
            self._writer.pause(self._clock())
            self.phase = Phase.PAUSED
        elif self.phase is Phase.PAUSED:
            self._writer.resume(self._clock())
            self.phase = Phase.RECORDING
        else:
            return
        self.on_change()

    def stop(self, done=None):
        """Stop (or cancel) and call done() once the application is idle."""
        if self.phase is Phase.STARTING:
            if done:
                self._waiters.append(done)
            self._abandon(None)
            return
        if self.phase is Phase.IDLE:
            if done:
                done()
            return
        if done:
            self._waiters.append(done)
        if self.phase is Phase.FINISHING:
            return
        stopped_at = self._clock()
        self._writer.pause(stopped_at)
        self.phase = Phase.FINISHING
        self._generation += 1
        self._close_capture()
        self.on_change()
        self._background(lambda: self._writer.finish(stopped_at), self._finished)

    def _finished(self, error):
        if error is None:
            self.last_path = self._path
        else:
            self.last_error = str(error)
        self._path = None
        self._audio.release("recording")
        self._complete()
        if self.last_error is not None:
            self.on_error(self.last_error)

    def failed(self, message):
        if self.phase is Phase.STARTING:
            self._abandon(message)
        elif self.phase in (Phase.RECORDING, Phase.PAUSED):
            self.last_error = message
            self.stop()

    def _complete(self):
        self.phase = Phase.IDLE
        self.on_change()
        waiters, self._waiters = self._waiters, []
        for waiter in waiters:
            waiter()
