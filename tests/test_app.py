"""Ports of the upstream app, panel and recording-area checks. Runs headless."""
import os
import tempfile
import unittest
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PyQt6.QtCore import QEvent, QPoint, QPointF, Qt, qInstallMessageHandler  # noqa: E402
from PyQt6.QtGui import QKeyEvent, QMouseEvent  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from tests.fakes import device  # noqa: E402
from youcam.app import YouCamApp  # noqa: E402
from youcam.core import RecordingArea, RecordingPhase as Phase  # noqa: E402
from youcam.geometry import CameraShape, Corner, Rect  # noqa: E402
from youcam.media.camera import CameraState  # noqa: E402
from youcam.preferences import Preferences  # noqa: E402



def _quiet(kind, context, message):
    # The headless platform cannot stack or mask windows and says so every time.
    if not message.startswith("This plugin does not support"):
        print(message)


qInstallMessageHandler(_quiet)
qt = QApplication.instance() or QApplication([])


class FakeDevices:
    def __init__(self):
        self.camera_list = [device("cam1", "Cam One", default=True), device("cam2", "Cam Two")]

    def cameras(self):
        return list(self.camera_list)

    def microphones(self):
        return [device("mic1", "Mic One", default=True)]

    def subscribe(self, listener):
        pass


def pump():
    for _ in range(5):
        qt.processEvents()


def mouse(widget, kind, point, button=Qt.MouseButton.LeftButton):
    """Send a mouse event at a desktop position."""
    local = QPointF(*point) - QPointF(widget.pos())
    held = Qt.MouseButton.NoButton if kind == QEvent.Type.MouseButtonRelease else button
    event = QMouseEvent(kind, local, QPointF(*point), button, held, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(widget, event)


PRESS, MOVE, RELEASE = (QEvent.Type.MouseButtonPress, QEvent.Type.MouseMove,
                        QEvent.Type.MouseButtonRelease)


_menus = []     # actions only live as long as their menu


def find(menu, text):
    _menus.append(menu)
    for action in menu.actions():
        if action.text() == text:
            return action
    raise AssertionError(f"no {text!r} in {[a.text() for a in menu.actions()]}")


class AppTestCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "settings.json"
        self.app = self.launch()
        self.screen = self.app.screens()[0]

    def launch(self):
        app = YouCamApp(Preferences(self.path), devices=FakeDevices(), preview=True)
        self.addCleanup(app.shutdown)
        app.launch()
        pump()
        return app

    def pick(self, start, end):
        self.app.select_area()
        window = self.app.region_picker.windows[0]
        mouse(window, PRESS, start)
        mouse(window, MOVE, end)
        mouse(window, RELEASE, end)
        pump()


class CameraWindowTests(AppTestCase):
    def test_window_is_frameless_transparent_and_on_top(self):
        window = self.app.camera_window
        flags = window.windowFlags()
        self.assertTrue(flags & Qt.WindowType.FramelessWindowHint)
        self.assertTrue(flags & Qt.WindowType.WindowStaysOnTopHint)
        self.assertTrue(window.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground))
        self.assertEqual(window.windowTitle(), "YouCam")
        self.assertTrue(window.isVisible())

    def test_bad_saved_preferences_recover(self):
        Preferences(self.path).update({"shape": "hexagon", "originX": 1e6, "originY": 1e6, "width": "wide"})
        app = self.launch()
        self.assertEqual(app.camera_window.shape, CameraShape.CIRCLE)
        self.assertTrue(app.screens()[0].available.contains(app.frame()))

    def test_shapes_sizes_mirror_and_restore(self):
        menu = self.app.make_menu()
        shapes = find(menu, "Shape").menu()
        self.assertEqual(len(shapes.actions()), 3)
        for shape in CameraShape:
            find(self.app.make_menu(), "Shape").menu()
            find(find(self.app.make_menu(), "Shape").menu(), shape.title).trigger()
            frame = self.app.frame()
            self.assertEqual(self.app.camera_window.shape, shape)
            self.assertAlmostEqual(frame.width / frame.height, shape.aspect_ratio, delta=0.02)
            checked = [a for a in find(self.app.make_menu(), "Shape").menu().actions() if a.isChecked()]
            self.assertEqual([a.text() for a in checked], [shape.title])
        find(find(self.app.make_menu(), "Shape").menu(), "Circle").trigger()
        for name, width in [("Small", 180), ("Medium", 280), ("Large", 400)]:
            find(find(self.app.make_menu(), "Size").menu(), name).trigger()
            self.assertEqual(self.app.frame().width, width)
        find(find(self.app.make_menu(), "Size").menu(), "Decrease Size").trigger()
        self.assertLess(self.app.frame().width, 400)
        find(find(self.app.make_menu(), "Size").menu(), "Increase Size").trigger()
        self.assertAlmostEqual(self.app.frame().width, 400, delta=1)
        self.assertTrue(self.app.camera_window.mirrored)
        find(self.app.make_menu(), "Mirror Camera").trigger()
        self.assertFalse(self.app.camera_window.mirrored)
        find(find(self.app.make_menu(), "Shape").menu(), "Rectangle (16:9)").trigger()
        saved = self.app.frame()
        restored = self.launch()
        self.assertEqual(restored.camera_window.shape, CameraShape.RECTANGLE)
        self.assertFalse(restored.camera_window.mirrored)
        self.assertEqual(restored.frame(), saved)

    def test_hide_and_show(self):
        find(self.app.make_menu(), "Hide Camera").trigger()
        self.assertFalse(self.app.camera_window.isVisible())
        find(self.app.make_menu(), "Show Camera").trigger()
        self.assertTrue(self.app.camera_window.isVisible())

    def test_camera_choice_is_saved(self):
        find(find(self.app.make_menu(), "Camera").menu(), "Cam Two").trigger()
        self.assertEqual(self.app.preferences.get("cameraID"), "cam2")
        checked = [a for a in find(self.app.make_menu(), "Camera").menu().actions() if a.isChecked()]
        self.assertEqual([a.text() for a in checked], ["Cam Two"])

    def test_only_the_visible_shape_takes_clicks_and_paints(self):
        for shape in CameraShape:
            self.app.select_shape(shape)
            self.app.camera_window.set_state(CameraState("noCamera"))
            window = self.app.camera_window
            centre = QPoint(window.width() // 2, window.height() // 2)
            self.assertTrue(window.mask().contains(centre))
            self.assertFalse(window.mask().contains(QPoint(0, 0)))
            image = window.grab().toImage()
            self.assertEqual(image.pixelColor(0, 0).alpha(), 0, shape)
            self.assertEqual(image.pixelColor(20, window.height() // 2).alpha(), 255, shape)

    def test_frames_fill_the_shape_and_mirror(self):
        window = self.app.camera_window
        # Left half red, right half blue (BGRx).
        row = bytes((0, 0, 255, 255)) * 32 + bytes((255, 0, 0, 255)) * 32
        window.set_state(CameraState("running", "Cam"))
        window.set_frame((row * 64, 64, 64))
        middle = window.height() // 2
        image = window.grab().toImage()
        self.assertGreater(image.pixelColor(20, middle).blue(), 200, "mirrored by default")
        self.app.toggle_mirror()
        self.assertGreater(window.grab().toImage().pixelColor(20, middle).red(), 200)

    def test_menu_always_offers_quit_and_gain_control(self):
        menu = self.app.make_menu()
        self.assertTrue(find(menu, "Quit YouCam").isEnabled())
        audio = find(menu, "Audio Input").menu()
        self.assertTrue(any(type(a).__name__ == "QWidgetAction" for a in audio.actions()))
        tray = find(self.app.make_menu(widgets=False), "Audio Input").menu()
        find(tray, "Input Level and Gain…")
        find(audio, "No Audio").trigger()
        self.assertEqual(self.app.preferences.get("audioID"), "none")


class PopupTests(AppTestCase):
    def test_context_and_area_menus_stay_open(self):
        import gc
        from PyQt6.QtWidgets import QMenu
        shows = [lambda: self.app.camera_window._show_menu(QPoint(10, 10)),
                 lambda: self.app.panel.controls._area_menu()]
        for show in shows:
            show()
            gc.collect()
            pump()
            menus = [w for w in QApplication.topLevelWidgets() if isinstance(w, QMenu) and w.isVisible()]
            self.assertEqual(len(menus), 1)
            menus[0].close()
            pump()


class TrayTests(AppTestCase):
    def test_rebuilding_replaces_submenus_without_piling_up(self):
        from PyQt6.QtWidgets import QMenu
        menu = QMenu()
        self.app._populate(menu, widgets=False)
        for _ in range(3):
            self.app.select_shape(CameraShape.SQUARE)
            self.app._rebuild(menu)
            pump()
        after = {a.text(): a.menu() for a in menu.actions() if a.menu()}
        self.assertEqual(sorted(after), ["Audio Input", "Camera", "Recording Area", "Shape", "Size"])
        direct = menu.findChildren(QMenu, options=Qt.FindChildOption.FindDirectChildrenOnly)
        self.assertEqual(len(direct), 5)
        self.assertEqual([a.text() for a in after["Shape"].actions() if a.isChecked()], ["Square"])
        self.assertEqual(len(after["Audio Input"].actions()), 6)


    def test_tray_state_changes_only_when_something_visible_does(self):
        before = self.app._tray_state()
        self.app.devices_changed()          # the monitor repeats known devices at startup
        self.assertEqual(self.app._tray_state(), before)
        self.app.devices.camera_list = [device("cam3", "Cam Three")]
        self.app.devices_changed()
        self.assertNotEqual(self.app._tray_state(), before)


    def test_idle_refreshes_do_not_resend_icon_or_restyle(self):
        from unittest import mock

        from PyQt6.QtWidgets import QMenu
        self.app.tray = tray = mock.Mock()
        self.app._tray_menu = QMenu()
        self.addCleanup(setattr, self.app, "tray", None)
        for _ in range(3):
            self.app._update_ui()
        self.assertEqual(tray.setIcon.call_count, 1)
        self.assertEqual(tray.setToolTip.call_count, 1)
        controls = self.app.panel.controls.audio_controls
        with mock.patch.object(controls.source, "setStyleSheet") as restyle:
            controls.refresh()
            controls.refresh()
        restyle.assert_not_called()


class EveryActionTests(AppTestCase):
    """Run each handler once: a mistake in one only shows when it is used."""

    def setUp(self):
        super().setUp()
        import sys
        from unittest import mock
        self.errors = []                # PyQt reports exceptions in handlers here
        patches = [mock.patch.object(sys, "excepthook", lambda *e: self.errors.append(e[1])),
                   mock.patch("youcam.system.show_in_folder"),
                   mock.patch("youcam.system.open_sound_settings")]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    def dialogs(self):
        from PyQt6.QtWidgets import QMessageBox
        return [w for w in QApplication.topLevelWidgets() if isinstance(w, QMessageBox) and w.isVisible()]

    def test_every_menu_entry(self):
        self.app.recorder.last_path = self.path

        def paths(menu, prefix=()):
            for action in menu.actions():
                if action.menu():
                    yield from paths(action.menu(), prefix + (action.text(),))
                elif action.isEnabled() and action.text():
                    yield prefix + (action.text(),)

        every = [p for widgets in (True, False) for p in paths(self.app.make_menu(widgets=widgets))]
        self.assertIn(("How to Use YouCam",), every)
        for path in sorted(set(every), key=lambda p: (p[-1] == "Quit YouCam", p)):
            with self.subTest(path=path):
                menu = self.app.make_menu(widgets=path[-1] != "Input Level and Gain…")
                for title in path[:-1]:
                    menu = find(menu, title).menu()
                find(menu, path[-1]).trigger()
                pump()
                self.app.region_picker.cancel()
                pump()
                for box in self.dialogs():
                    box.close()
                if self.app._folder_dialog is not None:
                    self.app._folder_dialog.reject()
                # Back to the state the list of entries was made in.
                if self.app.panel.isVisible():
                    self.app.toggle_panel()
                if not self.app.visible:
                    self.app.toggle_visibility()
                self.assertEqual(self.errors, [])

    def test_help_dialog_opens(self):
        self.app.show_help()
        pump()
        self.assertEqual([b.text() for b in self.dialogs()], ["Your camera, without the window."])
        self.dialogs()[0].close()

    def test_recording_error_dialog_opens(self):
        self.app.preview = False
        self.addCleanup(setattr, self.app, "preview", True)
        self.app._show_recording_error("Disk full")
        pump()
        self.assertEqual([b.informativeText() for b in self.dialogs()], ["Disk full"])
        self.dialogs()[0].close()

    def test_panel_buttons_tray_click_and_second_launch(self):
        from PyQt6.QtWidgets import QSystemTrayIcon
        self.app._panel_play()
        self.app._panel_pause()
        self.app._tray_activated(QSystemTrayIcon.ActivationReason.Trigger)
        self.app.toggle_panel()
        self.app.activate()
        self.app.toggle_panel()
        self.app.toggle_visibility()
        self.app.activate()
        self.assertTrue(self.app.camera_window.isVisible())
        self.app.camera_window.close()
        pump()
        self.assertFalse(self.app.camera_window.isVisible(), "closing the window hides the camera")
        self.assertEqual(self.errors, [])


class RecordingFolderTests(AppTestCase):
    def choose(self):
        find(self.app.make_menu(), "Save Recordings To…").trigger()
        pump()
        return self.app._folder_dialog

    def test_choosing_a_folder_is_saved_and_reopens_there(self):
        chosen = self.path.parent / "movies"
        chosen.mkdir()
        dialog = self.choose()
        self.assertTrue(dialog.isVisible())
        dialog.setDirectory(str(chosen))
        dialog.accept()
        pump()
        self.assertEqual(Preferences(self.path).get("recordingFolder"), str(chosen))
        dialog = self.choose()
        self.assertEqual(Path(dialog.directory().absolutePath()), chosen)
        dialog.reject()

    def test_cancel_keeps_the_previous_choice(self):
        dialog = self.choose()
        dialog.setDirectory(str(self.path.parent))
        dialog.reject()
        pump()
        self.assertIsNone(self.app.preferences.get("recordingFolder"))

    def test_asking_twice_brings_the_same_dialog_back(self):
        from unittest import mock
        first = self.choose()
        with mock.patch.object(first, "show", wraps=first.show) as shown:
            self.assertIs(self.choose(), first)
        shown.assert_called_once()
        self.assertTrue(first.isVisible())
        first.reject()

    def test_recording_uses_the_chosen_folder(self):
        errors = []
        self.app.recorder.on_error = errors.append
        self.app.recorder._capture_factory = lambda target: self.fail("asked to share the screen")
        self.app.preferences.set("recordingFolder", str(self.path.parent / "unplugged"))
        self.app.recorder.start(self.app.selected_target)
        self.assertEqual((self.app.recorder.phase, len(errors)), (Phase.IDLE, 1))
        self.assertIn("unplugged", errors[0])

    def test_long_folder_name_is_shortened_in_the_panel(self):
        folder = "Screen recordings from the quarterly planning workshops"
        self.app.recorder.last_path = self.path.parent / folder / "movie.mov"
        self.app._update_ui()
        status = self.app.panel.controls.status
        self.assertIn("…", status.text())
        self.assertLessEqual(status.fontMetrics().horizontalAdvance(status.text()), status.width())
        self.assertEqual(status.toolTip(), f"Saved to {folder}")

    def test_locked_while_recording(self):
        dialog = self.choose()
        self.app.recorder.phase = Phase.RECORDING
        self.addCleanup(setattr, self.app.recorder, "phase", Phase.IDLE)
        self.assertFalse(find(self.app.make_menu(), "Save Recordings To…").isEnabled())
        dialog.setDirectory(str(self.path.parent))
        dialog.accept()
        pump()
        self.assertIsNone(self.app.preferences.get("recordingFolder"))


class AreaTests(AppTestCase):
    def test_default_is_whole_screen(self):
        self.assertEqual(self.app.area, RecordingArea.whole_screen())
        geometry = self.screen.geometry
        self.assertEqual(self.app.selected_target.rect, Rect(0, 0, geometry.width, geometry.height))
        self.assertIsNone(self.app.area_overlay.shade)
        self.assertTrue(find(self.app.make_area_menu(), "Whole Screen").isChecked())

    def test_selection_cancel_restore_and_whole_screen(self):
        find(find(self.app.make_menu(), "Recording Area").menu(), "Select Area…").trigger()
        self.assertTrue(self.app.region_picker.is_selecting)
        self.app.region_picker.cancel()
        pump()
        self.pick((90, 100), (410, 280))
        self.assertFalse(self.app.region_picker.is_selecting)
        self.assertEqual(self.app.recorder.phase, Phase.IDLE)
        self.assertFalse(self.app.panel.isVisible())
        target = self.app.selected_target
        self.assertEqual(target.rect, Rect(90, 100, 320, 180))
        shade = self.app.area_overlay.shade
        self.assertTrue(shade.isVisible())
        self.assertTrue(shade.windowFlags() & Qt.WindowType.WindowTransparentForInput)
        self.assertEqual(shade.selection, Rect(90, 100, 320, 180))
        self.assertTrue(find(self.app.make_area_menu(), "Select Area…").isChecked())

        self.app.select_area()
        self.assertIsNone(self.app.area_overlay.shade)
        picker = self.app.region_picker.windows[0]
        QApplication.sendEvent(picker, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape,
                                                 Qt.KeyboardModifier.NoModifier))
        pump()
        self.assertEqual(self.app.selected_target, target)
        self.assertTrue(self.app.area_overlay.shade.isVisible())

        restored = self.launch()
        self.assertEqual(restored.selected_target, target)
        self.assertEqual(len(restored.area_overlay.handles), 4)
        self.assertFalse(restored.panel.isVisible())

        find(self.app.make_area_menu(), "Whole Screen").trigger()
        self.assertIsNone(self.app.area_overlay.shade)
        self.assertEqual(self.app.area_overlay.handles, {})
        self.assertEqual(self.app.preferences.load_area(self.app.screens()), RecordingArea.whole_screen())

    def test_tiny_drag_does_not_select(self):
        self.pick((100, 100), (120, 300))
        self.assertTrue(self.app.region_picker.is_selecting)
        self.app.region_picker.cancel()

    def test_shade_leaves_selection_clear(self):
        self.pick((170, 120), (630, 380))
        image = self.app.area_overlay.shade.grab().toImage()
        self.assertEqual(image.pixelColor(400, 250).alpha(), 0)
        self.assertEqual(image.pixelColor(170, 120).alpha(), 0, "the border stays outside the recording")
        self.assertAlmostEqual(image.pixelColor(10, 10).alpha() / 255, 0.4, delta=0.02)

    def test_corner_handles_resize_live_and_save(self):
        self.pick((100, 120), (420, 300))
        original = self.app.selected_target
        for corner, opposite in [(Corner.TOP_LEFT, Corner.BOTTOM_RIGHT), (Corner.TOP_RIGHT, Corner.BOTTOM_LEFT),
                                 (Corner.BOTTOM_LEFT, Corner.TOP_RIGHT), (Corner.BOTTOM_RIGHT, Corner.TOP_LEFT)]:
            self.app.set_area(RecordingArea.region(original))
            handle = self.app.area_overlay.handles[corner]
            point = corner.point(original.rect)
            centre = handle.geometry().center()
            self.assertLessEqual(abs(centre.x() - point[0]) + abs(centre.y() - point[1]), 2)
            grab = (handle.x() + 15, handle.y() + 10)        # off centre
            mouse(handle, PRESS, grab)
            mouse(handle, MOVE, grab)
            self.assertEqual(self.app.selected_target, original, "the area must not jump")
            dx = -37 if corner.is_left else 37
            dy = -23 if corner.is_top else 23
            mouse(handle, MOVE, (grab[0] + dx // 2, grab[1] + dy // 2))
            mouse(handle, MOVE, (grab[0] + dx, grab[1] + dy))
            target = self.app.selected_target
            self.assertEqual((target.rect.width, target.rect.height), (357, 203))
            self.assertEqual(opposite.point(target.rect), opposite.point(original.rect))
            self.assertEqual(self.app.area_overlay.shade.selection, target.rect)
            self.assertIn("357 × 203", self.app.panel.controls.area_button.text())
            mouse(handle, RELEASE, (grab[0] + dx, grab[1] + dy))
            mouse(handle, MOVE, grab, Qt.MouseButton.NoButton)
            self.assertEqual(self.app.selected_target, target)
            self.assertEqual(self.app.preferences.load_area(self.app.screens()).target.rect, target.rect)

    def test_locking_hides_handles_and_cancels_drag(self):
        self.pick((100, 120), (420, 300))
        overlay = self.app.area_overlay
        handle = overlay.handles[Corner.TOP_RIGHT]
        grab = (handle.x() + 12, handle.y() + 12)
        mouse(handle, PRESS, grab)
        before = self.app.selected_target
        overlay.editable = False
        self.assertTrue(not any(h.isVisible() for h in overlay.handles.values()))
        self.assertTrue(overlay.shade.isVisible())
        mouse(handle, MOVE, (grab[0] + 50, grab[1] - 50))
        overlay.editable = True
        self.assertTrue(all(h.isVisible() for h in overlay.handles.values()))
        mouse(handle, MOVE, (grab[0] + 50, grab[1] - 50))
        self.assertEqual(self.app.selected_target, before)

    def test_screen_change_that_invalidates_area_returns_to_whole_screen(self):
        self.pick((100, 120), (420, 300))
        real = self.app.screens
        small = [s.__class__(s.id, s.name, Rect(0, 0, 200, 200), Rect(0, 0, 200, 200), 1) for s in real()]
        self.app.screens = lambda: small
        self.app.screens_changed()
        self.assertEqual(self.app.area, RecordingArea.whole_screen())
        self.assertIsNone(self.app.area_overlay.shade)


class PanelTests(AppTestCase):
    def test_transport_buttons_follow_the_phase(self):
        controls = self.app.panel.controls
        buttons = [controls.play, controls.pause, controls.stop]
        actions = []
        controls.on_play = lambda: actions.append("play")
        controls.on_pause = lambda: actions.append("pause")
        controls.on_stop = lambda: actions.append("stop")
        for phase, enabled in [(Phase.IDLE, [True, False, False]), (Phase.STARTING, [False, False, True]),
                               (Phase.RECORDING, [False, True, True]), (Phase.PAUSED, [True, False, True]),
                               (Phase.FINISHING, [False, False, False])]:
            with self.subTest(phase=phase):
                controls.update_state(phase, "Test", "Whole Screen", False)
                self.assertEqual([b.isEnabled() for b in buttons], enabled)
                self.assertEqual(controls.area_button.isEnabled(), not phase.busy)
                del actions[:]
                for button in buttons:
                    self.assertFalse(button.icon().isNull())
                    button.click()
                self.assertEqual(actions, [n for n, on in zip(["play", "pause", "stop"], enabled) if on])
                if phase is Phase.PAUSED:
                    self.assertEqual(controls.play.accessibleName(), "Resume recording")
                if phase is Phase.STARTING:
                    self.assertEqual(controls.stop.accessibleName(), "Cancel recording")
        controls.update_state(Phase.IDLE, "Ready", "Whole Screen", True)
        self.assertFalse(controls.play.isEnabled() or controls.area_button.isEnabled())

    def test_show_hide_and_gain(self):
        self.assertFalse(self.app.panel.isVisible())
        find(self.app.make_menu(), "Show Recording Panel").trigger()
        self.assertTrue(self.app.panel.isVisible())
        find(self.app.make_menu(), "Hide Recording Panel")
        self.app.panel.controls.audio_controls.slider.setValue(-12)
        self.assertEqual(self.app.preferences.get("audioGainDB"), -12)
        self.app.panel.controls.close_button.click()
        self.assertFalse(self.app.panel.isVisible())

    def test_preview_mode_never_records(self):
        self.app.toggle_recording()
        self.assertEqual(self.app.recorder.phase, Phase.IDLE)

    def test_glib_callbacks_run_inside_the_qt_loop(self):
        from gi.repository import GLib
        got = []
        GLib.idle_add(lambda: got.append(True) and False)
        pump()
        self.assertEqual(got, [True])


if __name__ == "__main__":
    unittest.main()
