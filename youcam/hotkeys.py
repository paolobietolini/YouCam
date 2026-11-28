"""Global shortcuts through xdg-desktop-portal (KDE Plasma, GNOME 48 or later)."""
from gi.repository import Gio, GLib

from . import APP_ID, portal

INTERFACE = "org.freedesktop.portal.GlobalShortcuts"
SHORTCUTS = [("toggle-recording", "Start or stop recording", "CTRL+ALT+LOGO+r"),
             ("toggle-pause", "Pause or resume recording", "CTRL+ALT+LOGO+p")]


def register_application(connection=None):
    """Tell the portal who we are. Must precede any other portal call, and only
    works once the desktop file is installed (youcam --install)."""
    try:
        connection = connection or Gio.bus_get_sync(Gio.BusType.SESSION, None)
        connection.call_sync(portal.NAME, portal.PATH, "org.freedesktop.host.portal.Registry",
                             "Register", GLib.Variant("(sa{sv})", (APP_ID, {})), None,
                             Gio.DBusCallFlags.NONE, 2000, None)
        return True
    except GLib.Error:
        return False


class GlobalShortcuts:
    def __init__(self, on_record, on_pause, on_change=lambda: None, connection=None):
        self._actions = {"toggle-recording": on_record, "toggle-pause": on_pause}
        self._on_change = on_change
        self._requests = portal.Requests(connection)
        self._session = None
        self.available = True
        self.problem = None

    def start(self):
        try:
            self._requests.call(
                INTERFACE, "CreateSession", "(a{sv})", (),
                {"session_handle_token": GLib.Variant("s", portal.token())},
                self._created, self._failed)
        except GLib.Error as error:
            self._failed(2, error.message)

    def _created(self, results):
        self._session = results["session_handle"]
        self._requests.subscribe(INTERFACE, "Activated", portal.PATH, self._activated)
        shortcuts = [(ident, {"description": GLib.Variant("s", text),
                              "preferred_trigger": GLib.Variant("s", trigger)})
                     for ident, text, trigger in SHORTCUTS]
        self._requests.call(INTERFACE, "BindShortcuts", "(oa(sa{sv})sa{sv})",
                            (self._session, shortcuts, ""), {}, self._bound, self._failed)

    def _bound(self, results):
        # The desktop may register a shortcut without giving it any keys.
        assigned = [ident for ident, properties in results.get("shortcuts") or []
                    if properties.get("trigger_description", "assigned")]
        self.available = len(assigned) == len(SHORTCUTS)
        self._on_change()

    def _activated(self, parameters):
        session, ident = parameters[0], parameters[1]
        if session == self._session and ident in self._actions:
            self._actions[ident]()

    def _failed(self, code, message):
        self.available = False
        self.problem = message
        if message:
            print(f"YouCam: global shortcuts are unavailable: {message}")
        self._on_change()

    def shutdown(self):
        self._requests.close(self._session)
