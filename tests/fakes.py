from youcam.core import RecordingFailure
from youcam.media.devices import Device


def device(ident, name=None, default=False):
    return Device(ident, name or ident, default)


class Scheduler:
    """Manual replacement for main-loop timers."""

    def __init__(self):
        self.pending = []

    def __call__(self, seconds, callback):
        self.pending.append(callback)

    def run(self):
        pending, self.pending = self.pending, []
        for callback in pending:
            callback()


class FakeStream:
    def __init__(self, device, on_data, on_error, fail=None):
        self.device, self.on_data, self.on_error, self.fail = device, on_data, on_error, fail
        self.started = self.stopped = False

    def start(self):
        if self.fail:
            raise RecordingFailure(self.fail)
        self.started = True

    def stop(self):
        self.stopped = True


class Streams:
    def __init__(self):
        self.made = []
        self.fail = None

    def __call__(self, device, on_data, on_error):
        stream = FakeStream(device, on_data, on_error, self.fail)
        self.made.append(stream)
        return stream

    @property
    def last(self):
        return self.made[-1]


class FakeWriter:
    def __init__(self):
        self.calls = []
        self.fail_finish = None
        self.fail_begin = None
        self.problem = None
        self.audio = []

    def begin(self, path, size, audio):
        if self.fail_begin:
            raise RecordingFailure(self.fail_begin)
        path.write_bytes(b"movie")
        self.calls.append(("begin", size, audio))

    def consume_video(self, buffer, time):
        self.calls.append(("video", time))

    def append_audio(self, samples, time):
        self.audio.append((list(samples), time))

    def pause(self, time):
        self.calls.append(("pause", time))

    def resume(self, time):
        self.calls.append(("resume", time))

    def keepalive(self, time):
        self.calls.append(("keepalive", time))

    def elapsed(self, now):
        return 3725.0

    def error(self):
        return self.problem

    def finish(self, time):
        self.calls.append(("finish", time))
        if self.fail_finish:
            raise RecordingFailure(self.fail_finish)

    def abort(self):
        self.calls.append(("abort",))
