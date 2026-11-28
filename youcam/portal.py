"""Calls to xdg-desktop-portal, which replies through request objects."""
import itertools
import os

from gi.repository import Gio, GLib

NAME = "org.freedesktop.portal.Desktop"
PATH = "/org/freedesktop/portal/desktop"
_tokens = itertools.count(1)


def token():
    return f"youcam{os.getpid()}_{next(_tokens)}"


class Requests:
    def __init__(self, connection=None):
        self._connection = connection
        self._subscriptions = []
        self.closed = False

    @property
    def connection(self):
        if self._connection is None:
            self._connection = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        return self._connection

    def subscribe(self, interface, member, path, callback):
        """callback(unpacked parameters) for a portal signal."""
        subscription = self.connection.signal_subscribe(
            NAME, interface, member, path, None, Gio.DBusSignalFlags.NONE,
            lambda *a: None if self.closed else callback(a[-1].unpack()))
        self._subscriptions.append(subscription)
        return subscription

    def call(self, interface, method, signature, arguments, options, then, failed):
        """then(results) on success. failed(code, message): code 1 means the user declined."""
        handle = token()
        sender = self.connection.get_unique_name()[1:].replace(".", "_")
        path = f"{PATH}/request/{sender}/{handle}"

        def response(parameters):
            self.connection.signal_unsubscribe(subscription)
            self._subscriptions.remove(subscription)
            code, results = parameters
            if code != 0:
                failed(code, None)
                return
            try:
                then(results)
            except Exception as error:
                failed(2, str(error))

        subscription = self.subscribe("org.freedesktop.portal.Request", "Response", path, response)
        options = dict(options, handle_token=GLib.Variant("s", handle))

        def called(connection, result):
            try:
                connection.call_finish(result)
            except GLib.Error as error:
                if not self.closed:
                    failed(2, error.message)

        self.connection.call(NAME, PATH, interface, method,
                             GLib.Variant(signature, (*arguments, options)), None,
                             Gio.DBusCallFlags.NONE, -1, None, called)

    def close(self, session=None):
        if self.closed:
            return
        self.closed = True
        if self._connection is None:
            return
        for subscription in self._subscriptions:
            self._connection.signal_unsubscribe(subscription)
        self._subscriptions.clear()
        if session:
            self._connection.call(NAME, session, "org.freedesktop.portal.Session", "Close",
                                  None, None, Gio.DBusCallFlags.NONE, -1, None, None)
