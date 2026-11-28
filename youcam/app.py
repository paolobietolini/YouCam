"""The application: windows, menus and the logic connecting them."""
from pathlib import Path

from PyQt6.QtCore import QObject, QStandardPaths, Qt, QTimer
from PyQt6.QtGui import QAction, QActionGroup, QGuiApplication, QIcon, QKeySequence
from PyQt6.QtWidgets import (QApplication, QDialog, QFileDialog, QMenu, QMessageBox, QSystemTrayIcon,
                             QWidgetAction)

from . import geometry, system
from .core import RecordingArea, RecordingFailure, RecordingPhase as Phase, RecordingTarget, ScreenInfo
from .geometry import CameraShape, Rect
from .hotkeys import GlobalShortcuts
from .kwin import WindowPolicy
from .media.audio import AudioController
from .media.camera import CameraController
from .media.devices import DeviceMonitor
from .media.screen import ScreenCapture
from .media.writer import RecordingWriter
from .recorder import RecordingController
from .ui import to_qrect, to_rect
from .ui.area import AreaOverlay
from .ui.camera import CameraWindow
from .ui.icon import app_icon
from .ui.panel import AudioControls, RecordingPanel
from .ui.region import RegionPicker

SIZES = [("Small", 180), ("Medium", 280), ("Large", 400), ("Extra Large", 560)]

HELP = """Drag the camera to move it. Scroll to resize. Right-click the camera or recording panel for controls.

Your recording area is remembered across restarts. Choose Select Area and drag a rectangle to prepare a region. The surrounding screen stays dimmed; your selected area stays clear. Drag the white corner dots to fine-tune the area before recording. Choose Whole Screen to remove the dimming.

Start Recording when ready; the first time, the system asks which screen to share. Movies are saved automatically to your Desktop, or to the folder you pick with Save Recordings To. Ctrl+Alt+Meta+R starts/stops; Ctrl+Alt+Meta+P pauses/resumes.

Audio Input selects the microphone and offers an input-level slider and live meter.

Show Recording Panel displays optional controls. On KDE Plasma 6.6 or later the controls and menus stay out of your recordings. Hide Camera lets you record just the screen."""


def system_screens():
    found = []
    primary = QGuiApplication.primaryScreen()
    screens = sorted(QGuiApplication.screens(), key=lambda s: s is not primary)
    for screen in screens:
        identity = " ".join(filter(None, (screen.manufacturer(), screen.model(), screen.serialNumber())))
        ident = identity if screen.serialNumber() else screen.name()
        found.append(ScreenInfo(ident, screen.name(), to_rect(screen.geometry()),
                                to_rect(screen.availableGeometry()), screen.devicePixelRatio()))
    return found


def desktop_directory():
    path = Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DesktopLocation)
                or Path.home() / "Desktop")
    path.mkdir(parents=True, exist_ok=True)
    return path


class YouCamApp(QObject):
    def __init__(self, preferences, devices=None, preview=False):
        """preview mode opens no devices, shortcuts or tray icon, and never records."""
        super().__init__()
        self.preferences = preferences
        self.preview = preview
        self.screens = system_screens
        self._owns_devices = devices is None
        self.devices = devices or DeviceMonitor()
        self.camera = CameraController(preferences, self.devices.cameras)
        writer = RecordingWriter()
        self.audio = AudioController(preferences, self.devices.microphones, writer)
        if preview:
            self.audio.monitor = lambda reason, enabled: None
        self.recorder = RecordingController(
            writer, self.audio,
            lambda target: ScreenCapture(preferences, target, self.screens()),
            lambda: preferences.recording_directory(desktop_directory))
        self.region_picker = RegionPicker()
        self.area_overlay = AreaOverlay()
        self.area = RecordingArea.whole_screen()
        self.visible = True
        self.camera_window = None
        self.panel = None
        self.hotkeys = None
        self.policy = None
        self.tray = None
        self._tray_menu = None
        self._tray_signature = None
        self._tray_status = None
        self._tray_icon = None
        self._tray_tooltip = None
        self._folder_dialog = None
        self._quitting = False
        self._closed = False
        self._tick = QTimer(self, interval=250)
        self._tick.timeout.connect(self.recorder.tick)
        self._screen_timer = QTimer(self, singleShot=True, interval=300)
        self._screen_timer.timeout.connect(self.screens_changed)

    # Startup and shutdown

    def launch(self):
        self.area = self.preferences.load_area(self.screens())
        shape = self.preferences.get("shape")
        shape = next((s for s in CameraShape if s.value == shape), CameraShape.CIRCLE)

        self.camera_window = window = CameraWindow()
        window.shape = shape
        window.mirrored = self.preferences.get("mirrored") is not False
        window.setGeometry(to_qrect(self._restored_frame(shape)))
        window.on_resize = lambda delta: self.resize_camera(self.frame().width + delta)
        window.on_moved = self._save_geometry
        window.on_close = lambda: self._window_closed(self.toggle_visibility)
        window.make_menu = self.make_menu
        self._add_keys(window)

        self.panel = RecordingPanel(self.audio)
        self.panel.make_menu = self.make_menu
        self.panel.on_close = lambda: self._window_closed(self.toggle_panel)
        controls = self.panel.controls
        controls.make_area_menu = self.make_area_menu
        controls.on_play = self._panel_play
        controls.on_pause = self._panel_pause
        controls.on_stop = lambda: self.recorder.stop()
        controls.on_hide = self.toggle_panel

        self.recorder.on_change = self._update_ui
        self.recorder.on_error = self._show_recording_error
        self.area_overlay.on_change = self._area_dragged
        self.area_overlay.on_shown = self._raise_floating
        self.camera.on_change = self._camera_changed
        self.camera.on_frame = self._camera_frame

        qt = QApplication.instance()
        qt.screenAdded.connect(self._watch_screen)
        qt.screenRemoved.connect(lambda _: self._screen_timer.start())
        for screen in qt.screens():
            self._watch_screen(screen, changed=False)

        if not self.preview:
            self._start_integration()
        window.show()
        self._refresh_overlay()
        self._update_ui()
        self._tick.start()
        if self.preview:
            self.camera.refresh()
        else:
            self.camera.show()

    def _start_integration(self):
        # Install the window policy first, so it sees every window.
        self.policy = WindowPolicy()
        self.policy.start()
        self.hotkeys = GlobalShortcuts(self.toggle_recording, self.recorder.toggle_pause,
                                       self._invalidate_tray)
        self.hotkeys.start()
        system.watch_sleep(lambda: self.recorder.stop())

        self.devices.subscribe(self.devices_changed)
        self.audio.on_change = self._update_ui
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray = QSystemTrayIcon(app_icon(), self)
            self._tray_menu = QMenu()
            self.tray.setContextMenu(self._tray_menu)
            self.tray.activated.connect(self._tray_activated)
            self.tray.show()

    def devices_changed(self):
        self.camera.refresh()
        self.audio.refresh()
        self._update_ui()

    def shutdown(self):
        if self._closed:
            return
        self._closed = self._quitting = True
        self._tick.stop()
        if self.camera_window is not None:
            self._save_geometry()
        self.region_picker.cancel()
        self.area_overlay.hide()
        if self.hotkeys:
            self.hotkeys.shutdown()
        self.audio.shutdown()
        self.camera.on_change = lambda: None
        self.camera.shutdown()
        for window in (self.panel, self.camera_window):
            if window is not None:
                window.hide()
                window.deleteLater()
        if self.tray:
            self.tray.hide()
        if self.policy:
            self.policy.stop()
        if self._owns_devices:
            self.devices.stop()

    def quit(self):
        """Finish and save any recording before leaving."""
        if self._quitting:
            return
        self._quitting = True

        def leave():
            self.shutdown()
            QApplication.instance().quit()

        if self.recorder.phase.busy:
            self.recorder.stop(leave)
        else:
            leave()

    def activate(self):
        """Another launch of the application: bring something useful to the front."""
        if self.recorder.phase.busy or self.panel.isVisible():
            if not self.panel.isVisible():
                self.toggle_panel()
            self.panel.raise_()
            return
        if not self.visible:
            self.toggle_visibility()
        self._fit_on_screen()
        self.camera_window.raise_()

    def _window_closed(self, hide):
        """Closing a window (for instance Alt+F4) hides it."""
        if self._quitting:
            return True
        QTimer.singleShot(0, hide)
        return False

    # Camera geometry

    def frame(self):
        return to_rect(self.camera_window.geometry())

    def _primary(self):
        return self.screens()[0]

    def _camera_screen(self):
        screens = self.screens()
        centre = self.camera_window.geometry().center()
        point = Rect(centre.x(), centre.y(), 1, 1)
        return max(screens, key=lambda s: s.geometry.intersection_area(point))

    def _restored_frame(self, shape):
        width = self.preferences.number("width", 280)
        x, y = self.preferences.get("originX"), self.preferences.get("originY")
        screens = [s.available for s in self.screens()]
        return geometry.restored((x, y), width, shape, screens, screens[0])

    def _save_geometry(self):
        if self.camera_window is not None:
            frame = self.frame()
            self.preferences.update({"width": frame.width, "originX": frame.x, "originY": frame.y})

    def _set_frame(self, frame):
        self.camera_window.setGeometry(to_qrect(frame))
        self._save_geometry()

    def resize_camera(self, width):
        self._set_frame(geometry.resized(self.frame(), width, self.camera_window.shape,
                                         self._camera_screen().available))

    def _fit_on_screen(self):
        self.resize_camera(self.frame().width)

    def select_shape(self, shape):
        width = self.frame().width
        self.camera_window.shape = shape
        self.preferences.set("shape", shape.value)
        self.resize_camera(width)
        self._invalidate_tray()

    def toggle_mirror(self):
        mirrored = not self.camera_window.mirrored
        self.camera_window.mirrored = mirrored
        self.preferences.set("mirrored", mirrored)
        self._invalidate_tray()

    def reset_position(self):
        self._set_frame(geometry.initial(self.frame().width, self.camera_window.shape,
                                         self._primary().available))

    def toggle_visibility(self):
        self.visible = not self.visible
        if self.visible:
            self.camera_window.show()
            if not self.preview:
                self.camera.show()
        else:
            self.camera_window.hide()
            self.camera.hide()
        self._update_ui()

    def _camera_changed(self):
        self.camera_window.set_state(self.camera.state)
        self._update_ui()

    def _camera_frame(self):
        frame = self.camera.take_frame()
        if frame is not None and self.visible:
            self.camera_window.set_frame(frame)

    # Recording area

    @property
    def selected_target(self):
        if self.recorder.phase.busy:
            return self.recorder.target
        screens = {s.id: s for s in self.screens()}
        if self.area.mode == "wholeScreen":
            return RecordingTarget.full_screen(self._camera_screen())
        screen = screens.get(self.area.screen_id)
        if screen is None:
            return None
        if self.area.mode == "display":
            return RecordingTarget.full_screen(screen)
        origin = screen.geometry
        return RecordingTarget.region(screen, self.area.target.rect.translated(origin.x, origin.y))

    @property
    def area_name(self):
        if self.area.mode == "wholeScreen":
            return "Whole Screen"
        if self.area.mode == "display":
            return next((s.name for s in self.screens() if s.id == self.area.screen_id),
                        "Disconnected Display")
        rect = self.area.target.rect
        return f"Selected Area ({int(rect.width)} × {int(rect.height)})"

    def set_area(self, area):
        if self.recorder.phase.busy or self._quitting:
            return
        self.area = area
        self.preferences.save_area(area)
        self._refresh_overlay()
        self._update_ui()

    def _area_dragged(self, target):
        if self.recorder.phase.busy or self._quitting:
            return
        self.area = RecordingArea.region(target)
        self.preferences.save_area(self.area)
        self._update_ui()

    def _refresh_overlay(self):
        if not self.region_picker.is_selecting and not self._quitting and self.area.mode == "region":
            screen = next((s for s in self.screens() if s.id == self.area.screen_id), None)
            if screen is not None:
                self.area_overlay.show(self.area.target, screen)
                return
        self.area_overlay.hide()

    def _raise_floating(self):
        """Keep the camera and controls above the dimming."""
        for window in (self.camera_window, self.panel):
            if window is not None and window.isVisible():
                window.raise_()

    def select_area(self):
        if self.recorder.phase.busy or self.region_picker.is_selecting:
            return
        self.area_overlay.hide()

        def chosen(target):
            if self._quitting:
                return
            if target is not None:
                self.set_area(RecordingArea.region(target))
            else:
                self._refresh_overlay()
                self._update_ui()

        self.region_picker.select(self.screens(), chosen)
        self._update_ui()

    def _watch_screen(self, screen, changed=True):
        screen.geometryChanged.connect(lambda _: self._screen_timer.start())
        screen.availableGeometryChanged.connect(lambda _: self._screen_timer.start())
        if changed:
            self._screen_timer.start()

    def screens_changed(self):
        if self._quitting:
            return
        screens = {s.id: s for s in self.screens()}
        if not screens:
            return
        self.region_picker.cancel()
        self._fit_on_screen()
        valid = self.area.mode == "wholeScreen" or self.area.screen_id in screens
        if valid and self.area.mode == "region":
            size = screens[self.area.screen_id].geometry
            valid = Rect(0, 0, size.width, size.height).contains(self.area.target.rect)
        target = self.recorder.target
        lost = self.recorder.phase.busy and target is not None and target.screen_id not in screens
        if not valid:
            self.area = RecordingArea.whole_screen()
        if self.recorder.phase.busy and (not valid or lost):
            self.recorder.stop()
        self._refresh_overlay()
        self._update_ui()

    # Recording

    def toggle_recording(self):
        if self.preview:
            return
        if self.recorder.phase.busy:
            self.recorder.stop()
        elif not self.region_picker.is_selecting:
            target = self.selected_target
            if target is not None:
                self.recorder.start(target)

    def _panel_play(self):
        if self.recorder.phase is Phase.PAUSED:
            self.recorder.toggle_pause()
        elif self.recorder.phase is Phase.IDLE:
            self.toggle_recording()

    def _panel_pause(self):
        if self.recorder.phase is Phase.RECORDING:
            self.recorder.toggle_pause()

    def toggle_panel(self):
        if self.panel.isVisible():
            self.panel.hide()
            self.audio.monitor("panel", False)
        else:
            screen = self._camera_screen().available
            self.panel.move(round(screen.x + (screen.width - self.panel.width()) / 2),
                            round(screen.bottom - self.panel.height() - 40))
            self.panel.show()
            self.panel.raise_()
            self.audio.monitor("panel", True)
        self._update_ui()

    def choose_recording_folder(self):
        if self.recorder.phase.busy:
            return
        if self._folder_dialog is None:
            try:
                current = self.preferences.recording_directory(desktop_directory)
            except RecordingFailure:
                current = desktop_directory()
            dialog = QFileDialog(None, "Save Recordings To", str(current))
            dialog.setFileMode(QFileDialog.FileMode.Directory)
            dialog.setOption(QFileDialog.Option.ShowDirsOnly)
            dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            dialog.finished.connect(self._folder_dialog_closed)
            self._folder_dialog = dialog
        else:
            # The desktop draws this dialog, so raising it has no effect: show it afresh.
            self._folder_dialog.hide()
        self._folder_dialog.show()
        self._folder_dialog.raise_()
        self._folder_dialog.activateWindow()

    def _folder_dialog_closed(self, result):
        dialog, self._folder_dialog = self._folder_dialog, None
        # A recording started meanwhile keeps the folder it began with.
        if result == QDialog.DialogCode.Accepted.value and not self.recorder.phase.busy:
            self.preferences.set("recordingFolder", dialog.selectedFiles()[0])

    def _show_recording_error(self, message):
        if self._quitting or self.preview:
            return
        box = QMessageBox(QMessageBox.Icon.Warning, "YouCam", "Recording stopped")
        box.setInformativeText(message)
        box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        box.open()
        box.raise_()
        self._message = box

    def show_help(self):
        box = QMessageBox(QMessageBox.Icon.NoIcon, "How to Use YouCam", "Your camera, without the window.")
        box.setInformativeText(HELP)
        box.addButton("Got It", QMessageBox.ButtonRole.AcceptRole)
        box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        box.open()
        self._message = box

    # Interface state

    def _update_ui(self):
        if self.panel is None or self._closed:
            return
        busy = self.recorder.phase.busy
        self.area_overlay.editable = not busy and not self.region_picker.is_selecting and not self._quitting
        self.panel.controls.update_state(self.recorder.phase, self.recorder.status, self.area_name,
                                         self.region_picker.is_selecting)
        self._update_tray()

    def _invalidate_tray(self):
        self._tray_signature = None
        self._update_tray()

    def _update_tray(self):
        if self.tray is None or self._closed:
            return
        phase = self.recorder.phase
        name = ("media-record" if phase is Phase.RECORDING else
                "media-playback-pause" if phase is Phase.PAUSED else
                "" if self.visible else "camera-off")
        if name != self._tray_icon:
            self._tray_icon = name
            self.tray.setIcon(QIcon.fromTheme(name, app_icon()) if name else app_icon())
        tooltip = f"YouCam — {self.recorder.status if phase.busy else self.camera.state.menu_title}"
        if tooltip != self._tray_tooltip:
            self._tray_tooltip = tooltip
            self.tray.setToolTip(tooltip)
        signature = self._tray_state()
        if signature != self._tray_signature:
            # Rebuild only on real changes, so an open menu is not disturbed.
            self._tray_signature = signature
            self._rebuild(self._tray_menu)
        elif self._tray_status is not None:
            self._tray_status.setText(self.recorder.status)

    def _tray_state(self):
        """Everything the tray menu shows, apart from the running time."""
        return (self.recorder.phase, self.camera.state, self.area, self.visible,
                self.panel.isVisible(), self.region_picker.is_selecting, self.recorder.last_path,
                self.camera.selected_id, self.audio.selected_id, self.camera_window.shape,
                self.camera_window.mirrored, round(self.frame().width),
                tuple((d.id, d.name) for d in self.camera.devices),
                tuple((d.id, d.name) for d in self.audio.devices))

    def _rebuild(self, menu):
        """Refill the tray menu with new submenus. (Re-adding an old submenu confuses
        the desktop's tray, which then asks for entries that no longer exist.)"""
        for child in menu.findChildren(QMenu, options=Qt.FindChildOption.FindDirectChildrenOnly) + \
                menu.findChildren(QActionGroup, options=Qt.FindChildOption.FindDirectChildrenOnly):
            child.setParent(None)
            child.deleteLater()
        menu.clear()
        self._populate(menu, widgets=False)

    def _tray_activated(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self.activate()

    # Menus

    @staticmethod
    def _action(menu, text, handler=None, checked=None, enabled=True, key=None):
        action = QAction(text, menu)
        if handler:
            action.triggered.connect(lambda _=False: handler())
        else:
            enabled = False
        if checked is not None:
            action.setCheckable(True)
            action.setChecked(checked)
        if key:
            action.setShortcut(QKeySequence(key))
        action.setEnabled(enabled)
        menu.addAction(action)
        return action

    @staticmethod
    def _submenu(menu, title, enabled=True):
        child = QMenu(title, menu)
        menu.addMenu(child)
        child.menuAction().setEnabled(enabled)
        return child

    def make_menu(self, widgets=True):
        menu = QMenu()
        self._populate(menu, widgets)
        return menu

    def make_area_menu(self, menu=None):
        menu = menu if menu is not None else QMenu("Recording Area")
        enabled = not self.recorder.phase.busy and not self.region_picker.is_selecting
        group = QActionGroup(menu)
        choices = [("Whole Screen", self.select_whole_screen, self.area.mode == "wholeScreen"),
                   ("Select Area…", self.select_area, self.area.mode == "region")]
        screens = self.screens()
        if len(screens) > 1:
            choices.append(None)
            choices += [(f"Whole Screen — {s.name}",
                         lambda ident=s.id: self.set_area(RecordingArea.display(ident)),
                         self.area == RecordingArea.display(s.id)) for s in screens]
        for choice in choices:
            if choice is None:
                menu.addSeparator()
                continue
            text, handler, checked = choice
            group.addAction(self._action(menu, text, handler, checked, enabled))
        return menu

    def select_whole_screen(self):
        self.set_area(RecordingArea.whole_screen())

    def _populate(self, menu, widgets):
        add, phase = self._action, self.recorder.phase
        add(menu, "YouCam")
        add(menu, self.camera.state.menu_title)
        status = add(menu, self.recorder.status)
        if not widgets:
            self._tray_status = status
        add(menu, f"Area: {self.area_name}")
        menu.addSeparator()

        add(menu, "Stop Recording" if phase.busy else "Start Recording", self.toggle_recording,
            enabled=phase is not Phase.FINISHING and not self.region_picker.is_selecting)
        if phase in (Phase.RECORDING, Phase.PAUSED):
            add(menu, "Resume Recording" if phase is Phase.PAUSED else "Pause Recording",
                self.recorder.toggle_pause)
        self.make_area_menu(self._submenu(
            menu, "Recording Area", not phase.busy and not self.region_picker.is_selecting))
        add(menu, "Save Recordings To…", self.choose_recording_folder, enabled=not phase.busy)
        add(menu, "Hide Recording Panel" if self.panel and self.panel.isVisible()
            else "Show Recording Panel", self.toggle_panel)
        if self.hotkeys and not self.hotkeys.available:
            add(menu, "Global shortcuts unavailable")
        if self.recorder.last_path:
            add(menu, "Show Last Recording in Folder",
                lambda: system.show_in_folder(self.recorder.last_path))
        menu.addSeparator()

        add(menu, "Hide Camera" if self.visible else "Show Camera", self.toggle_visibility)
        cameras = self._submenu(menu, "Camera")
        group = QActionGroup(cameras)
        if not self.camera.devices:
            add(cameras, "No cameras available")
        for device in self.camera.devices:
            group.addAction(add(cameras, device.name,
                                lambda ident=device.id: self.camera.select(ident),
                                device.id == self.camera.selected_id))
        self._populate_audio(self._submenu(menu, "Audio Input"), widgets)

        shapes = self._submenu(menu, "Shape")
        group = QActionGroup(shapes)
        for shape in CameraShape:
            group.addAction(add(shapes, shape.title, lambda s=shape: self.select_shape(s),
                                shape is self.camera_window.shape))
        sizes = self._submenu(menu, "Size")
        group = QActionGroup(sizes)
        for name, width in SIZES:
            group.addAction(add(sizes, name, lambda w=width: self.resize_camera(w),
                                abs(self.frame().width - width) < 1))
        sizes.addSeparator()
        add(sizes, "Increase Size", lambda: self.resize_camera(self.frame().width * 1.15))
        add(sizes, "Decrease Size", lambda: self.resize_camera(self.frame().width / 1.15))
        add(menu, "Mirror Camera", self.toggle_mirror, self.camera_window.mirrored)
        add(menu, "Move to Bottom Right", self.reset_position)
        menu.addSeparator()

        add(menu, "Retry Camera", self.retry_camera)
        add(menu, "How to Use YouCam", self.show_help)
        menu.addSeparator()
        add(menu, "Quit YouCam", self.quit)

    def _populate_audio(self, menu, widgets):
        idle = not self.recorder.phase.busy
        group = QActionGroup(menu)
        group.addAction(self._action(menu, "No Audio", lambda: self.audio.select("none"),
                                     not self.audio.has_audio, idle))
        for device in self.audio.devices:
            group.addAction(self._action(menu, device.name,
                                         lambda ident=device.id: self.audio.select(ident),
                                         device.id == self.audio.selected_id, idle))
        menu.addSeparator()
        if widgets:
            control = QWidgetAction(menu)
            control.setDefaultWidget(AudioControls(self.audio, parent=menu))
            menu.addAction(control)
            # The meter is live while this menu is open.
            menu.aboutToShow.connect(lambda: self.audio.monitor("menu", True))
            menu.aboutToHide.connect(lambda: self.audio.monitor("menu", False))
        else:
            # Tray menus cannot hold sliders; the recording panel has them.
            self._action(menu, "Input Level and Gain…",
                         lambda: self.panel.isVisible() or self.toggle_panel())
        menu.addSeparator()
        self._action(menu, "Sound Settings…", system.open_sound_settings)

    def retry_camera(self):
        if not self.visible:
            self.toggle_visibility()
        elif not self.preview:
            self.camera.retry()

    def _add_keys(self, window):
        """Keyboard shortcuts while the camera has the focus."""
        keys = [(str(i + 1), lambda s=shape: self.select_shape(s))
                for i, shape in enumerate(CameraShape)]
        keys += [("+", lambda: self.resize_camera(self.frame().width * 1.15)),
                 ("-", lambda: self.resize_camera(self.frame().width / 1.15)),
                 ("H", self.toggle_visibility), ("Ctrl+Q", self.quit)]
        for key, handler in keys:
            action = QAction(window)
            action.setShortcut(QKeySequence(key))
            action.triggered.connect(lambda _=False, h=handler: h())
            window.addAction(action)
