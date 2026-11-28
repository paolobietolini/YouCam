"""Camera selection, state and frames."""
import re
import threading
from dataclasses import dataclass

from ..core import RecordingFailure
from . import devices as devicelib
from .stream import Stream

START_TIMEOUT = 8


@dataclass(frozen=True)
class CameraState:
    kind: str = "idle"
    detail: str = ""

    @property
    def menu_title(self):
        return {"idle": "Camera paused", "starting": f"Starting {self.detail}…",
                "running": self.detail, "noCamera": "No camera connected",
                "permissionDenied": "Camera access required", "failed": "Camera unavailable"}[self.kind]

    @property
    def message(self):
        return {"running": None,
                "idle": ("Camera paused", "Show the camera from the tray menu."),
                "starting": ("Starting camera…", "Your camera will appear here."),
                "noCamera": ("No camera connected", "Connect a camera to get started."),
                "permissionDenied": ("Camera access needed", "Allow your user to open /dev/video devices."),
                "failed": ("Camera unavailable", self.detail)}[self.kind]


def _formats(device):
    caps = device.handle.get_caps()
    found = []
    for index in range(caps.get_size() if caps else 0):
        text = caps.get_structure(index).to_string()
        sizes = [re.search(rf"\b{key}=\(int\)(\d+)", text) for key in ("width", "height")]
        rates = re.findall(r"(\d+)/(\d+)", text.split("framerate=", 1)[1].split(";")[0].split("}")[0]) \
            if "framerate=" in text else []
        if all(sizes) and rates:
            fps = max(int(a) / int(b) for a, b in rates if int(b))
            name = caps.get_structure(index).get_name()
            found.append((name, int(sizes[0].group(1)), int(sizes[1].group(1)), fps))
    return found


def description(chosen):
    """GStreamer elements turning the chosen camera format into BGRx frames."""
    if chosen and chosen[0] in ("image/jpeg", "video/x-raw"):
        kind, width, height = chosen[:3]
        decode = f"capsfilter caps={kind},width={width},height={height}"
        if kind == "image/jpeg":
            decode += " ! jpegdec"
    else:
        decode = "decodebin"
    return (f"{decode} ! queue max-size-buffers=2 leaky=downstream ! videoconvert "
            "! video/x-raw,format=BGRx")


def camera_stream(device, on_frame, on_error):
    """Frames are delivered as (BGRx bytes, width, height) on a streaming thread."""
    element = device.handle.create_element(None)
    if element is None:
        raise RecordingFailure("This camera could not be opened. Try another camera.")
    def sample(buffer, caps, _):
        structure = caps.get_structure(0)
        width, height = structure.get_value("width"), structure.get_value("height")
        on_frame((buffer.extract_dup(0, buffer.get_size()), width, height))

    chosen = devicelib.choose_format(_formats(device))
    stream = Stream(element, description(chosen), sample, on_error)
    stream.sink.set_property("max-buffers", 1)
    return stream


def _glib_post(callback):
    from gi.repository import GLib
    GLib.idle_add(lambda: (callback(), False)[1])


def _glib_schedule(seconds, callback):
    from gi.repository import GLib
    GLib.timeout_add(int(seconds * 1000), lambda: (callback(), False)[1])


class CameraController:
    """Interface-thread object. Streams report from their own threads via post()."""

    def __init__(self, preferences, list_devices, stream_factory=camera_stream,
                 schedule=_glib_schedule, post=_glib_post):
        self._preferences = preferences
        self._list = list_devices
        self._factory = stream_factory
        self._schedule = schedule
        self._post = post
        self._stream = None
        self._generation = 0
        self._wanted = False
        self._configured = None
        self._lock = threading.Lock()
        self._frame = None
        self.devices = []
        self.selected_id = None
        self.state = CameraState()
        self.on_change = lambda: None
        self.on_frame = lambda: None

    def show(self):
        self._wanted = True
        self.refresh()

    def hide(self):
        self._wanted = False
        self._stop()
        self._set(CameraState())

    def retry(self):
        if self._wanted:
            self._stop()
            self.refresh()

    def select(self, ident):
        self._preferences.set("cameraID", ident)
        self.selected_id = ident
        if self._wanted:
            self._start()
        self.on_change()

    def refresh(self):
        self.devices = self._list()
        self.selected_id = devicelib.choose(self.devices, self._preferences.get("cameraID"),
                                            self.selected_id)
        if self._wanted:
            self._start()
        self.on_change()

    def take_frame(self):
        """The newest unshown frame, or None."""
        with self._lock:
            frame, self._frame = self._frame, None
        return frame

    def _set(self, state):
        self.state = state
        self.on_change()

    def _stop(self):
        self._generation += 1
        self._configured = None
        if self._stream is not None:
            self._stream.stop()
            self._stream = None
        with self._lock:
            self._frame = None

    def _fail(self, message):
        self._stop()
        kind = "permissionDenied" if "permission denied" in message.lower() else "failed"
        self._set(CameraState(kind, message))

    def _start(self):
        device = next((d for d in self.devices if d.id == self.selected_id), None)
        if device is None:
            self._stop()
            self._set(CameraState("noCamera"))
            return
        if self._configured == device.id:
            return
        self._stop()
        request = self._generation
        self._configured = device.id
        self._set(CameraState("starting", device.name))

        def current():
            return self._generation == request and self._wanted

        def frame(data):
            if self._generation != request:
                return
            with self._lock:
                pending, self._frame = self._frame is not None, data
            if not pending:
                self._post(delivered)

        def delivered():
            if current():
                if self.state.kind != "running":
                    self._set(CameraState("running", device.name))
                self.on_frame()

        def error(message):
            if current():
                self._fail(message)

        def timeout():
            if current() and self.state.kind == "starting":
                self._fail("The camera could not start. Close other camera apps or choose Retry Camera.")

        try:
            self._stream = self._factory(device, frame, error)
            # Do not block the interface while the camera opens.
            if isinstance(self._stream, Stream):
                self._stream.start(timeout=0)
            else:
                self._stream.start()
        except Exception as problem:
            self._fail(str(problem))
            return
        self._schedule(START_TIMEOUT, timeout)

    def shutdown(self):
        self._wanted = False
        self._stop()
