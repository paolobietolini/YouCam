import argparse
import os
import signal
import sys
import time

REQUIRED_ELEMENTS = {
    "gstreamer1.0-plugins-base": ["appsrc", "appsink", "videoconvert", "videoscale", "audioconvert"],
    "gstreamer1.0-plugins-good": ["v4l2src", "pulsesrc", "jpegdec", "videocrop", "qtmux"],
    "gstreamer1.0-plugins-bad": ["h264parse", "aacparse"],
    "gstreamer1.0-plugins-ugly": ["x264enc"],
    "gstreamer1.0-libav": ["avenc_aac"],
    "gstreamer1.0-pipewire": ["pipewiresrc"],
}


def missing_requirements():
    """["element (package)"] for GStreamer elements that are not installed."""
    from .media import Gst
    return [f"{element} ({package})" for package, elements in REQUIRED_ELEMENTS.items()
            for element in elements if Gst.ElementFactory.find(element) is None]


def microphone_test():
    """Developer check: sample the meter briefly, without saving any audio."""
    from gi.repository import GLib

    from .media.audio import AudioController
    from .media.devices import DeviceMonitor
    from .preferences import Preferences

    class Discard:
        count = 0

        def append_audio(self, samples, when):
            self.count += len(samples)

    devices, sink = DeviceMonitor(), Discard()
    audio = AudioController(Preferences(), devices.microphones, sink)
    try:
        audio.acquire("test")
    except Exception as error:
        print(f"Microphone test failed: {error}")
        return 1
    end = time.monotonic() + 2
    while time.monotonic() < end:
        GLib.MainContext.default().iteration(False)
        time.sleep(0.005)
    audio.shutdown()
    devices.stop()
    print(f"Microphone: {audio.devices and audio.name}; samples received in 2 s: {sink.count}")
    return 0 if sink.count > 48000 else 1


def main(argv=None):
    parser = argparse.ArgumentParser(prog="youcam", description="Floating camera overlay and screen recorder.")
    parser.add_argument("--toggle-recording", action="store_true", help="start or stop recording")
    parser.add_argument("--toggle-pause", action="store_true", help="pause or resume recording")
    parser.add_argument("--install", action="store_true", help="add to the application menu (current user)")
    parser.add_argument("--uninstall", action="store_true", help="remove from the application menu")
    parser.add_argument("--smoke-test", action="store_true",
                        help="open the windows briefly, without camera, microphone or recording")
    parser.add_argument("--microphone-test", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    missing = missing_requirements()
    if missing:
        print("YouCam needs these GStreamer elements:\n  " + "\n  ".join(missing), file=sys.stderr)
        return 1
    if args.microphone_test:
        return microphone_test()

    # Floating, self-positioned windows need X11 (XWayland on a Wayland desktop).
    os.environ["QT_QPA_PLATFORM"] = "offscreen" if args.install or args.uninstall else "xcb"

    from PyQt6.QtCore import QTimer
    from PyQt6.QtWidgets import QApplication

    from . import APP_ID, VERSION, system
    from .hotkeys import register_application
    from .ui.icon import app_icon, app_pixmap

    qt = QApplication(sys.argv[:1])
    qt.setApplicationName("youcam")
    qt.setApplicationVersion(VERSION)
    # Naming a desktop file that does not exist makes the portal refuse us.
    installed = system.installed_files()[0].exists()
    if installed:
        qt.setDesktopFileName(APP_ID)
    qt.setWindowIcon(app_icon())
    qt.setQuitOnLastWindowClosed(False)

    if args.install:
        for path in system.install(app_pixmap()):
            print(f"Installed {path}")
        return 0
    if args.uninstall:
        system.uninstall()
        print("Removed YouCam from the application menu.")
        return 0

    command = ("toggle-recording" if args.toggle_recording else
               "toggle-pause" if args.toggle_pause else "activate")
    if not args.smoke_test:
        if system.send_to_running(command):
            return 0
        if command != "activate":
            print("YouCam is not running.", file=sys.stderr)
            return 1
        if installed:
            register_application()      # Qt older than 6.9 does not do this itself

    from .app import YouCamApp
    from .preferences import Preferences, default_path

    app = YouCamApp(Preferences(None if args.smoke_test else default_path()), preview=args.smoke_test)
    app.launch()

    if args.smoke_test:
        app.toggle_panel()
        print(f"Cameras: {[d.name for d in app.camera.devices]}")
        print(f"Microphones: {[d.name for d in app.audio.devices]}")
        print(f"Screens: {[(s.name, s.geometry.width, s.geometry.height) for s in app.screens()]}")

        def finish():
            app.shutdown()
            qt.quit()

        QTimer.singleShot(2000, finish)
        return qt.exec()

    def handle(received):
        {"activate": app.activate, "toggle-recording": app.toggle_recording,
         "toggle-pause": app.recorder.toggle_pause}[received]()

    server = system.InstanceServer(handle)
    # Python runs signal handlers between events; the recording tick provides them.
    for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(number, lambda *_: QTimer.singleShot(0, app.quit))
    qt.commitDataRequest.connect(lambda _: app.quit())
    code = qt.exec()
    app.shutdown()
    server.close()
    return code


if __name__ == "__main__":
    sys.exit(main())
