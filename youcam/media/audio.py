"""Microphone selection, software gain, level meter and recording samples."""
import time
from array import array

from ..core import SAMPLE_RATE, AudioLevel, RecordingFailure, apply_gain
from . import Gst, devices as devicelib
from .stream import Stream

METER_INTERVAL = 0.05


def microphone_stream(device, on_samples, on_error):
    """Delivers mono 48 kHz float samples and their capture time."""
    element = None
    if device.node:
        element = Gst.ElementFactory.make("pulsesrc")
        if element is not None:
            element.set_property("device", device.node)
            element.set_property("client-name", "YouCam")
    if element is None:
        element = device.handle.create_element(None)
    if element is None:
        raise RecordingFailure("This microphone cannot be opened.")

    def sample(buffer, _, when):
        samples = array("f")
        data = buffer.extract_dup(0, buffer.get_size())
        samples.frombytes(data[:len(data) // 4 * 4])
        on_samples(samples, when)

    description = ("audioconvert ! audioresample ! audio/x-raw,format=F32LE,"
                   f"rate={SAMPLE_RATE},channels=1,layout=interleaved")
    stream = Stream(element, description, sample, on_error)
    stream.sink.set_property("drop", False)
    return stream


class AudioController:
    """The microphone runs while anything (panel, menu, recording) needs it."""

    def __init__(self, preferences, list_devices, writer, stream_factory=microphone_stream):
        self._preferences = preferences
        self._list = list_devices
        self._writer = writer
        self._factory = stream_factory
        self._reasons = set()
        self._stream = None
        self._generation = 0
        self._pending = AudioLevel()
        self._last_meter = 0.0
        self.level = AudioLevel()
        self.on_change = lambda: None
        self.on_device_lost = lambda: None
        self.on_failure = lambda message: None
        self.devices = list_devices()
        saved = preferences.get("audioID")
        self.selected_id = saved or devicelib.choose(self.devices, None, None) or "none"
        self.gain_db = min(12, max(-36, preferences.number("audioGainDB", 0)))
        self._gain = 10 ** (self.gain_db / 20)
        self.status = "Microphone idle" if self.has_audio else "Audio off"
        if self.has_audio and self._device() is None:
            self.status = "Microphone disconnected"

    @property
    def has_audio(self):
        return self.selected_id != "none"

    @property
    def name(self):
        if not self.has_audio:
            return "No Audio"
        device = self._device()
        return device.name if device else "Microphone unavailable"

    def _device(self):
        return next((d for d in self.devices if d.id == self.selected_id), None)

    def _idle_status(self):
        return "Microphone idle" if self.has_audio else "Audio off"

    def _stop(self):
        self._generation += 1
        if self._stream is not None:
            self._stream.stop()
            self._stream = None
        self._pending = AudioLevel()
        self.level = AudioLevel()

    def _start(self):
        if self._stream is not None or not self.has_audio:
            return
        device = self._device()
        if device is None:
            raise RecordingFailure("The selected microphone is disconnected. Choose another Audio Input.")
        request = self._generation

        def samples(data, when):
            if request != self._generation:
                return
            level = apply_gain(data, self._gain)
            self._pending.peak = max(self._pending.peak, level.peak)
            self._pending.clipped = self._pending.clipped or level.clipped
            now = time.monotonic()
            if now - self._last_meter >= METER_INTERVAL:
                self.level, self._pending = self._pending, AudioLevel()
                self._last_meter = now
            self._writer.append_audio(data, when)

        def error(message):
            if request == self._generation and self._reasons:
                self._stop()
                self.status = message
                self.on_change()
                self.on_failure(message)

        stream = None
        try:
            stream = self._factory(device, samples, error)
            stream.start()
        except RecordingFailure as problem:
            if stream is not None:
                stream.stop()
            self.status = str(problem)
            self.on_change()
            raise
        self._stream = stream
        self.status = device.name
        self.on_change()

    def acquire(self, reason):
        """Start the microphone for reason; raises RecordingFailure."""
        self._reasons.add(reason)
        self._start()

    def release(self, reason):
        self._reasons.discard(reason)
        if not self._reasons:
            self._stop()
            if self.status != "Microphone disconnected":
                self.status = self._idle_status()
            self.on_change()

    def monitor(self, reason, enabled):
        if not enabled:
            self.release(reason)
            return
        try:
            self.acquire(reason)
        except RecordingFailure:
            pass                    # shown in the status line

    def select(self, ident):
        self.selected_id = ident
        self._preferences.set("audioID", ident)
        self._stop()
        self.status = self._idle_status()
        if self._reasons:
            self.monitor(next(iter(self._reasons)), True)
        self.on_change()

    def set_gain(self, decibels):
        self.gain_db = min(12, max(-36, decibels))
        self._preferences.set("audioGainDB", self.gain_db)
        self._gain = 10 ** (self.gain_db / 20)
        self.on_change()

    def refresh(self):
        was_disconnected = self.status == "Microphone disconnected"
        self.devices = self._list()
        if self.has_audio and self._device() is None:
            if not was_disconnected:
                self._stop()
                self.status = "Microphone disconnected"
                self.on_device_lost()
        elif was_disconnected:
            self.status = "Microphone idle"
            if self._reasons:
                self.monitor(next(iter(self._reasons)), True)
        self.on_change()

    def shutdown(self):
        self._reasons.clear()
        self._stop()
