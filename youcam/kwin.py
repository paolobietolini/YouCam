"""KDE window rules, applied through a small KWin script.

Like the macOS app, every YouCam window except the camera stays out of screen
recordings (Plasma 6.6 or later), and the floating windows follow all desktops."""
import os
import tempfile

from gi.repository import Gio, GLib

PLUGIN = "youcam-window-policy"

SCRIPT = """
function apply(w) {
    if (!w || w.pid !== %(pid)d) return;
    var camera = w.caption === "YouCam";
    if ("excludeFromCapture" in w) w.excludeFromCapture = !camera;
    if (w.keepAbove || w.dock || w.notification) w.onAllDesktops = true;
    if (!camera) { w.skipTaskbar = true; w.skipPager = true; w.skipSwitcher = true; }
}
workspace.windowList().forEach(apply);
workspace.windowAdded.connect(apply);
"""


class WindowPolicy:
    def __init__(self):
        self._bus = None
        self._path = None
        self.active = False

    def _call(self, path, interface, method, parameters=None):
        return self._bus.call_sync("org.kde.KWin", path, interface, method, parameters,
                                   None, Gio.DBusCallFlags.NONE, 2000, None)

    def _unload(self):
        self._call("/Scripting", "org.kde.kwin.Scripting", "unloadScript",
                   GLib.Variant("(s)", (PLUGIN,)))

    def start(self):
        """False if this desktop is not KDE Plasma."""
        try:
            self._bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            self._unload()
            descriptor, self._path = tempfile.mkstemp(
                prefix="youcam-", suffix=".js", dir=os.environ.get("XDG_RUNTIME_DIR"))
            with os.fdopen(descriptor, "w") as file:
                file.write(SCRIPT % {"pid": os.getpid()})
            number = self._call("/Scripting", "org.kde.kwin.Scripting", "loadScript",
                                GLib.Variant("(ss)", (self._path, PLUGIN))).unpack()[0]
            if number < 0:
                return False
            self._call(f"/Scripting/Script{number}", "org.kde.kwin.Script", "run")
            self.active = True
        except (GLib.Error, OSError):
            self.active = False
        return self.active

    def stop(self):
        if self.active:
            try:
                self._unload()
            except GLib.Error:
                pass
            self.active = False
        if self._path:
            try:
                os.unlink(self._path)
            except OSError:
                pass
            self._path = None
