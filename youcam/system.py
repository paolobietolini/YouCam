"""Desktop integration: sleep, one running instance, file manager and installation."""
import getpass
import os
import shutil
import sys
from pathlib import Path

from gi.repository import Gio, GLib
from PyQt6.QtCore import QProcess, QUrl
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtNetwork import QLocalServer, QLocalSocket

from . import APP_ID

COMMANDS = ("activate", "toggle-recording", "toggle-pause")


def watch_sleep(on_sleep):
    """Call on_sleep() just before the computer suspends."""
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
    except GLib.Error:
        return
    bus.signal_subscribe("org.freedesktop.login1", "org.freedesktop.login1.Manager",
                         "PrepareForSleep", "/org/freedesktop/login1", None,
                         Gio.DBusSignalFlags.NONE,
                         lambda *a: on_sleep() if a[-1].unpack()[0] else None)


def instance_name():
    return f"youcam-{getpass.getuser()}"


def send_to_running(command, name=None):
    """True if another instance accepted the command."""
    socket = QLocalSocket()
    socket.connectToServer(name or instance_name())
    if not socket.waitForConnected(500):
        return False
    socket.write(command.encode() + b"\n")
    socket.waitForBytesWritten(500)
    socket.disconnectFromServer()
    return True


class InstanceServer:
    def __init__(self, handle, name=None):
        name = name or instance_name()
        self._server = QLocalServer()
        self._server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        QLocalServer.removeServer(name)         # left over by a crash
        self._server.listen(name)

        def connected():
            socket = self._server.nextPendingConnection()

            def read():
                while socket.canReadLine():
                    command = bytes(socket.readLine()).decode(errors="replace").strip()
                    if command in COMMANDS:
                        handle(command)

            socket.readyRead.connect(read)
            socket.disconnected.connect(socket.deleteLater)
            read()

        self._server.newConnection.connect(connected)

    def close(self):
        self._server.close()


def show_in_folder(path):
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        bus.call_sync("org.freedesktop.FileManager1", "/org/freedesktop/FileManager1",
                      "org.freedesktop.FileManager1", "ShowItems",
                      GLib.Variant("(ass)", ([Path(path).as_uri()], "")), None,
                      Gio.DBusCallFlags.NONE, 3000, None)
    except GLib.Error:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(path).parent)))


def open_sound_settings():
    for command in (["systemsettings", "kcm_pulseaudio"], ["gnome-control-center", "sound"],
                    ["pavucontrol"]):
        if shutil.which(command[0]):
            QProcess.startDetached(command[0], command[1:])
            return


def _data_home():
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")


def installed_files():
    data = _data_home()
    return (data / "applications" / f"{APP_ID}.desktop",
            data / "icons" / "hicolor" / "256x256" / "apps" / f"{APP_ID}.png")


def desktop_entry(launcher):
    quoted = '"' + str(launcher).replace("\\", "\\\\").replace('"', '\\"') + '"'
    run = f"{sys.executable} {quoted}"
    return f"""[Desktop Entry]
Type=Application
Name=YouCam
Comment=Floating camera overlay and screen recorder
Exec={run}
Icon={APP_ID}
Categories=AudioVideo;Video;Recorder;
StartupNotify=false
Actions=toggle-recording;toggle-pause;

[Desktop Action toggle-recording]
Name=Start or Stop Recording
Exec={run} --toggle-recording

[Desktop Action toggle-pause]
Name=Pause or Resume Recording
Exec={run} --toggle-pause
"""


def install(icon_pixmap):
    """Add this copy of YouCam to the application menu of the current user."""
    entry, icon = installed_files()
    for path in (entry, icon):
        path.parent.mkdir(parents=True, exist_ok=True)
    entry.write_text(desktop_entry(Path(__file__).resolve().parent.parent / "youcam.py"))
    icon_pixmap.save(str(icon), "PNG")
    return entry, icon


def uninstall():
    for path in installed_files():
        path.unlink(missing_ok=True)
