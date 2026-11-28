"""Camera and microphone discovery."""
from dataclasses import dataclass, replace

from . import Gst


@dataclass
class Device:
    id: str
    name: str
    default: bool = False
    node: str = None          # PipeWire / PulseAudio node name
    card: str = None
    monitor: bool = False
    handle: object = None     # Gst.Device


def from_properties(name, properties, handle=None):
    ident = next((str(properties[k]) for k in ("node.name", "object.path", "device.path",
                                                "api.v4l2.path") if properties.get(k)), name)
    return Device(ident, name, str(properties.get("is-default", "")).lower() in ("true", "1"),
                  properties.get("node.name"), properties.get("api.v4l2.cap.card"),
                  properties.get("device.class") == "monitor", handle)


def arrange(found):
    """Drop output monitors, disambiguate identical names and sort."""
    inputs = [d for d in found if not d.monitor]
    names = [d.name for d in inputs]
    named = [replace(d, name=d.card) if names.count(d.name) > 1 and d.card else d for d in inputs]
    return sorted(named, key=lambda d: d.name.casefold())


def choose(found, preferred, current):
    ids = [d.id for d in found]
    default = next((d.id for d in found if d.default), None)
    for candidate in (preferred, current, default):
        if candidate in ids:
            return candidate
    return ids[0] if ids else None


def choose_format(formats):
    """From (media type, width, height, fps): the largest up to 720p, near 30 fps."""
    if not formats:
        return None
    fitting = [f for f in formats if f[1] <= 1280 and f[2] <= 720]

    def smoothness(f):
        return (min(f[3], 30), -abs(f[3] - 30), f[0] == "video/x-raw")

    if fitting:
        smooth = [f for f in fitting if f[3] >= 24] or fitting
        return max(smooth, key=lambda f: (f[1] * f[2], smoothness(f)))
    smallest = min(f[1] * f[2] for f in formats)
    return max((f for f in formats if f[1] * f[2] == smallest), key=smoothness)


class DeviceMonitor:
    def __init__(self):
        self._monitor = Gst.DeviceMonitor.new()
        self._monitor.add_filter("Video/Source", None)
        self._monitor.add_filter("Audio/Source", None)
        self._listeners = []
        bus = self._monitor.get_bus()
        bus.add_signal_watch()
        bus.connect("message", self._message)
        self._monitor.start()

    def _message(self, _, message):
        if message.type in (Gst.MessageType.DEVICE_ADDED, Gst.MessageType.DEVICE_REMOVED):
            for listener in list(self._listeners):
                listener()

    def subscribe(self, listener):
        self._listeners.append(listener)

    def _list(self, kind):
        found = []
        for handle in self._monitor.get_devices() or []:
            if kind not in handle.get_device_class():
                continue
            structure = handle.get_properties()
            properties = {}
            if structure is not None:
                for index in range(structure.n_fields()):
                    key = structure.nth_field_name(index)
                    try:
                        properties[key] = structure.get_value(key)
                    except TypeError:
                        pass            # types PyGObject cannot convert
            found.append(from_properties(handle.get_display_name(), properties, handle))
        return arrange(found)

    def cameras(self):
        return self._list("Video")

    def microphones(self):
        return self._list("Audio")

    def stop(self):
        self._listeners.clear()
        self._monitor.get_bus().remove_signal_watch()
        self._monitor.stop()
