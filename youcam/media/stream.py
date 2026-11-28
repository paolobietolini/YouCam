"""A GStreamer capture pipeline: source ! description ! appsink."""
import time

from ..core import RecordingFailure
from . import Gst


class Stream:
    def __init__(self, element, description, on_sample, on_error):
        """on_sample(buffer, caps, host_time) runs on a streaming thread;
        on_error(message) runs on the main loop."""
        self.element = element
        self._on_sample = on_sample
        self._on_error = on_error
        self._pipeline = Gst.Pipeline.new(None)
        # The monotonic system clock, so every pipeline shares the host timeline.
        self._pipeline.use_clock(Gst.SystemClock.obtain())
        tail = Gst.parse_bin_from_description(f"{description} ! appsink name=sink", True)
        sink = tail.get_by_name("sink")
        sink.set_property("sync", False)
        sink.set_property("emit-signals", True)
        sink.set_property("max-buffers", 64)
        sink.set_property("drop", True)
        sink.connect("new-sample", self._sample)
        self.sink = sink
        self._tail = tail
        self._pipeline.add(element)
        self._pipeline.add(tail)
        if not element.link(tail):
            # Some sources only expose their pad once running.
            element.connect("pad-added", lambda _, pad: pad.link(tail.get_static_pad("sink")))
        self._bus = self._pipeline.get_bus()
        self._watching = False

    def _sample(self, sink):
        sample = sink.emit("pull-sample")
        if sample is None:
            return Gst.FlowReturn.OK
        buffer = sample.get_buffer()
        now = time.monotonic()
        when = now
        if buffer.pts != Gst.CLOCK_TIME_NONE:
            running = sample.get_segment().to_running_time(Gst.Format.TIME, buffer.pts)
            if running != Gst.CLOCK_TIME_NONE:
                stamped = (self._pipeline.get_base_time() + running) / Gst.SECOND
                # Ignore sources whose timestamps are on some other clock.
                if abs(stamped - now) < 1:
                    when = stamped
        self._on_sample(buffer, sample.get_caps(), when)
        return Gst.FlowReturn.OK

    def start(self, timeout=3):
        self._bus.add_signal_watch()
        self._watching = True
        self._bus.connect("message::error", self._error)
        self._bus.connect("message::eos", lambda *_: self._on_error("The device stopped unexpectedly."))
        result = self._pipeline.set_state(Gst.State.PLAYING)
        if result != Gst.StateChangeReturn.FAILURE and timeout:
            result = self._pipeline.get_state(timeout * Gst.SECOND)[0]
        if result == Gst.StateChangeReturn.FAILURE:
            message = self._bus.pop_filtered(Gst.MessageType.ERROR)
            detail = message.parse_error()[0].message if message else "The device could not be started."
            self.stop()
            raise RecordingFailure(detail)

    def _error(self, _, message):
        self._on_error(message.parse_error()[0].message)

    def stop(self):
        if self._watching:
            self._bus.remove_signal_watch()
            self._watching = False
        self._pipeline.set_state(Gst.State.NULL)
