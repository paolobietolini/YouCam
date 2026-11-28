"""Screen sharing dialog outcomes, against a stand-in for the D-Bus connection."""
import unittest

from gi.repository import GLib

from youcam.core import RecordingTarget, ScreenInfo
from youcam.geometry import Rect
from youcam.hotkeys import GlobalShortcuts
from youcam.media.screen import ScreenCapture
from youcam.preferences import Preferences

SCREENS = [ScreenInfo("A", "Left", Rect(0, 0, 800, 600), Rect(0, 0, 800, 600), 1),
           ScreenInfo("B", "Right", Rect(800, 0, 800, 600), Rect(800, 0, 800, 600), 1)]


class Portal:
    """Answers each request with the next scripted (code, results)."""

    def __init__(self, replies):
        self.replies = dict(replies)
        self.calls = []
        self.handlers = {}

    def get_unique_name(self):
        return ":1.7"

    def signal_subscribe(self, sender, interface, member, path, arg, flags, callback):
        self.handlers[path, member] = callback
        return len(self.handlers)

    def signal_unsubscribe(self, ident):
        pass

    def call(self, name, path, interface, method, parameters, reply, flags, timeout, cancel, callback):
        arguments = parameters.unpack() if parameters else ()
        self.calls.append((method, arguments))
        if method in self.replies:
            handle = arguments[-1]["handle_token"]
            request = f"/org/freedesktop/portal/desktop/request/1_7/{handle}"
            answer = GLib.Variant("(ua{sv})", self.replies[method])
            self.handlers[request, "Response"](None, None, None, None, None, answer)


class ScreenSharingTests(unittest.TestCase):
    ok = {"CreateSession": (0, {"session_handle": GLib.Variant("s", "/session/1")}),
          "SelectSources": (0, {})}

    def open(self, replies, preferences=None, screen="A"):
        self.portal = Portal(replies)
        self.preferences = preferences or Preferences()
        target = RecordingTarget(screen, Rect(0, 0, 800, 600), 1, screen)
        self.outcome = []
        capture = ScreenCapture(self.preferences, target, SCREENS, self.portal)
        capture.open(lambda: self.outcome.append("ready"), self.outcome.append)
        self.addCleanup(capture.close)
        return capture

    def test_requests_monitor_with_cursor_and_remembered_choice(self):
        preferences = Preferences()
        preferences.set("screenTokens", {"A": "saved-token"})
        capture = self.open(self.ok, preferences)
        method, arguments = self.portal.calls[1]
        self.assertEqual(method, "SelectSources")
        options = arguments[1]
        self.assertEqual((options["types"], options["cursor_mode"], options["persist_mode"],
                          options["restore_token"]), (1, 2, 2, "saved-token"))
        capture.close()
        self.assertEqual(self.portal.calls[-1][0], "Close")

    def test_declining_is_not_an_error(self):
        self.open(dict(self.ok, Start=(1, {})))
        self.assertEqual(self.outcome, [None])

    def test_refusal_is_reported(self):
        self.open(dict(self.ok, Start=(2, {})))
        self.assertEqual(self.outcome, ["The system refused to share the screen."])

    def test_sharing_the_wrong_screen_is_explained_and_forgotten(self):
        streams = GLib.Variant("a(ua{sv})", [(42, {"position": GLib.Variant("(ii)", (0, 0))})])
        preferences = Preferences()
        preferences.set("screenTokens", {"B": "stale"})
        self.open(dict(self.ok, Start=(0, {"streams": streams,
                                           "restore_token": GLib.Variant("s", "new")})),
                  preferences, screen="B")
        self.assertEqual(len(self.outcome), 1)
        self.assertTrue(self.outcome[0].startswith("A different screen was shared"), self.outcome)
        self.assertEqual(preferences.get("screenTokens"), {})


class ShortcutTests(unittest.TestCase):
    def bind(self, *triggers):
        shortcuts = GLib.Variant("a(sa{sv})", [
            (ident, {"trigger_description": GLib.Variant("s", trigger)})
            for ident, trigger in zip(["toggle-recording", "toggle-pause"], triggers)])
        self.portal = Portal({"CreateSession": (0, {"session_handle": GLib.Variant("s", "/session/2")}),
                              "BindShortcuts": (0, {"shortcuts": shortcuts})})
        self.pressed = []
        keys = GlobalShortcuts(lambda: self.pressed.append("record"), lambda: self.pressed.append("pause"),
                               connection=self.portal)
        keys.start()
        self.addCleanup(keys.shutdown)
        return keys

    def test_assigned_shortcuts_are_available_and_dispatch(self):
        keys = self.bind("Meta+Ctrl+Alt+R", "Meta+Ctrl+Alt+P")
        self.assertTrue(keys.available)
        activated = self.portal.handlers["/org/freedesktop/portal/desktop", "Activated"]
        for session, ident in [("/session/2", "toggle-pause"), ("/other", "toggle-recording"),
                               ("/session/2", "toggle-recording")]:
            activated(None, None, None, None, None,
                      GLib.Variant("(osta{sv})", (session, ident, 0, {})))
        self.assertEqual(self.pressed, ["pause", "record"])

    def test_shortcuts_without_keys_count_as_unavailable(self):
        self.assertFalse(self.bind("", "").available)
        self.assertFalse(self.bind("Meta+Ctrl+Alt+R").available)


if __name__ == "__main__":
    unittest.main()
