"""Screen capture through xdg-desktop-portal ScreenCast and PipeWire."""
import os
import threading
import time
from dataclasses import replace

from gi.repository import Gio, GLib

from .. import portal
from ..core import RecordingFailure, crop_margins
from . import Gst
from .stream import Stream

SCREENCAST = "org.freedesktop.portal.ScreenCast"
FIRST_FRAME_TIMEOUT = 10


def mismatch(wanted, screens, properties):
    """An error if the user shared a different display from the selected one."""
    if len(screens) < 2 or "position" not in properties:
        return None
    x, y = properties["position"]
    if (abs(x - wanted.geometry.x) <= 2 and abs(y - wanted.geometry.y) <= 2):
        return None
    return (f"A different screen was shared. Start again and choose “{wanted.name}” "
            "in the screen sharing dialog.")


class CropPipeline:
    """Crops screen frames to the target area and scales them to the movie size.

    The movie size depends on how many pixels the screen really has, which is only
    known from the first frame: start() reports it, deliver() then forwards frames."""

    def __init__(self, source, target, screen_size):
        """source is a GStreamer description of a raw video source;
        screen_size is the screen's logical size, in the target's coordinates."""
        self._source = source
        self._target = target
        self._screen_size = screen_size
        self._stream = None
        self._size = None
        self._announced = False
        self._latest = None
        self._consumer = None
        self._lock = threading.Lock()

    def start(self, on_ready, on_error):
        """on_ready((width, height)) is called once, from a streaming thread."""
        self._on_ready = on_ready
        element = Gst.parse_bin_from_description(self._source, True)
        description = ("videoconvert n-threads=4 ! video/x-raw,format=BGRx ! videocrop name=crop "
                       "! videoscale n-threads=4 ! capsfilter name=size")
        self._stream = Stream(element, description, self._frame, on_error)
        self._stream.sink.set_property("max-buffers", 4)
        parts = self._stream.sink.get_parent()
        crop, size = parts.get_by_name("crop"), parts.get_by_name("size")
        crop.get_static_pad("sink").add_probe(Gst.PadProbeType.EVENT_DOWNSTREAM,
                                              self._caps, (crop, size))
        # A screen share only sends frames on change, so do not wait for one here.
        self._stream.start(timeout=0)

    def _caps(self, pad, info, elements):
        event = info.get_event()
        if event.type == Gst.EventType.CAPS:
            crop, size = elements
            structure = event.parse_caps().get_structure(0)
            frame = structure.get_value("width"), structure.get_value("height")
            if self._size is None:
                # The movie keeps its size even if the screen resolution changes.
                scale = frame[0] / self._screen_size[0]
                self._size = replace(self._target, scale=scale).pixel_size
                size.set_property("caps", Gst.Caps.from_string(
                    f"video/x-raw,format=BGRx,width={self._size[0]},height={self._size[1]},"
                    "pixel-aspect-ratio=1/1"))
            margins = crop_margins(self._target.rect, self._screen_size, frame)
            for name, value in zip(("left", "top", "right", "bottom"), margins):
                crop.set_property(name, value)
        return Gst.PadProbeReturn.OK

    def _frame(self, buffer, caps, when):
        with self._lock:
            if self._consumer is not None:
                self._consumer(buffer, when)
            else:
                self._latest = buffer
            announce, self._announced = not self._announced, True
        if announce:
            self._on_ready(self._size)

    def deliver(self, on_frame):
        """Forward frames to on_frame(buffer, host_time), starting with the current screen."""
        with self._lock:
            if self._latest is not None:
                on_frame(self._latest, time.monotonic())
                self._latest = None
            self._consumer = on_frame

    def stop(self):
        if self._stream is not None:
            self._stream.stop()
            self._stream = None


class ScreenCapture:
    """One portal session. open() may show the system's screen sharing dialog."""

    def __init__(self, preferences, target, screens, connection=None):
        self._preferences = preferences
        self._target = target
        self._screens = screens
        self._screen = next((s for s in screens if s.id == target.screen_id), None)
        self._requests = portal.Requests(connection)
        self._session = None
        self._pipeline = None
        self._fd = None
        self._closed = False
        self._timer = None
        self._on_lost = None
        self.output_size = None

    def _request(self, method, signature, arguments, options, then):
        def failed(code, message):
            if code == 1:
                self._fail(None)            # the user declined to share
            elif message:
                self._fail(f"Screen sharing is unavailable: {message}")
            else:
                self._fail("The system refused to share the screen.")

        def reply(results):
            try:
                then(results)
            except RecordingFailure as error:
                self._fail(str(error))

        self._requests.call(SCREENCAST, method, signature, arguments, options, reply, failed)

    def open(self, on_ready, on_error):
        """on_ready() once output_size is known; on_error(None) if the user declines."""
        self._on_ready, self._on_error = on_ready, on_error
        if self._screen is None:
            raise RecordingFailure("The selected display is no longer connected. Select another recording area.")
        self._request("CreateSession", "(a{sv})", (),
                      {"session_handle_token": GLib.Variant("s", portal.token())}, self._created)

    def _created(self, results):
        self._session = results["session_handle"]
        self._requests.subscribe("org.freedesktop.portal.Session", "Closed", self._session,
                                 self._session_closed)
        options = {"types": GLib.Variant("u", 1),            # monitors
                   "multiple": GLib.Variant("b", False),
                   "cursor_mode": GLib.Variant("u", 2),      # cursor drawn into the video
                   "persist_mode": GLib.Variant("u", 2)}     # remember the choice
        token = self._tokens().get(self._screen.id)
        if token:
            options["restore_token"] = GLib.Variant("s", token)
        self._request("SelectSources", "(oa{sv})", (self._session,), options, self._selected)

    def _tokens(self):
        saved = self._preferences.get("screenTokens")
        return saved if isinstance(saved, dict) else {}

    def _selected(self, _):
        self._request("Start", "(osa{sv})", (self._session, ""), {}, self._started)

    def _started(self, results):
        streams = results.get("streams") or []
        if not streams:
            raise RecordingFailure("No screen was shared.")
        node, properties = streams[0]
        problem = mismatch(self._screen, self._screens, properties)
        tokens = dict(self._tokens())
        tokens.pop(self._screen.id, None)
        if problem is None and results.get("restore_token"):
            tokens[self._screen.id] = results["restore_token"]
        self._preferences.set("screenTokens", tokens)
        if problem:
            raise RecordingFailure(problem)
        reply, descriptors = self._requests.connection.call_with_unix_fd_list_sync(
            portal.NAME, portal.PATH, SCREENCAST, "OpenPipeWireRemote",
            GLib.Variant("(oa{sv})", (self._session, {})), GLib.VariantType("(h)"),
            Gio.DBusCallFlags.NONE, -1, None, None)
        self._fd = descriptors.get(reply.unpack()[0])
        source = (f"pipewiresrc fd={self._fd} path={node} do-timestamp=true "
                  "always-copy=true ! capsfilter caps=video/x-raw")
        screen = self._screen.geometry
        self._pipeline = CropPipeline(source, self._target, (screen.width, screen.height))
        self._pipeline.start(lambda size: GLib.idle_add(self._first_frame, size), self._stream_error)
        self._timer = GLib.timeout_add_seconds(FIRST_FRAME_TIMEOUT, self._no_frames)

    def _first_frame(self, size):
        if not self._closed:
            self._cancel_timer()
            self.output_size = size
            self._on_ready()
        return False

    def _no_frames(self):
        self._timer = None
        if not self._closed:
            self._fail("No screen frames were received. Check screen sharing and try again.")
        return False

    def _cancel_timer(self):
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = None

    def _stream_error(self, message):
        if not self._closed:
            (self._on_lost or self._fail)(message)

    def start(self, on_frame, on_error):
        self._on_lost = on_error
        self._pipeline.deliver(on_frame)

    def _session_closed(self, *_):
        if self._closed:
            return
        self._session = None
        if self._on_lost:
            self._on_lost("Screen sharing was stopped by the system.")
        else:
            self._fail("Screen sharing was stopped by the system.")

    def _fail(self, message):
        self._on_error(message)

    def close(self):
        if self._closed:
            return
        self._closed = True
        self._cancel_timer()
        if self._pipeline:
            self._pipeline.stop()
        self._requests.close(self._session)
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None
