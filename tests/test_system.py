import os
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from unittest import mock

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PyQt6.QtWidgets import QApplication  # noqa: E402

from youcam import system  # noqa: E402
from youcam.__main__ import missing_requirements  # noqa: E402

qt = QApplication.instance() or QApplication([])


class InstanceTests(unittest.TestCase):
    def test_second_launch_hands_its_command_to_the_first(self):
        name = f"youcam-test-{uuid.uuid4().hex}"
        self.assertFalse(system.send_to_running("activate", name))
        got = []
        server = system.InstanceServer(got.append, name)
        self.addCleanup(server.close)
        for command in ("activate", "rm -rf", "toggle-recording"):
            self.assertTrue(system.send_to_running(command, name))
            for _ in range(20):
                qt.processEvents()
                time.sleep(0.002)
        self.assertEqual(got, ["activate", "toggle-recording"])


class InstallTests(unittest.TestCase):
    def test_install_and_uninstall_for_the_current_user(self):
        from youcam.ui.icon import app_pixmap
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, XDG_DATA_HOME=folder):
            entry, icon = system.install(app_pixmap())
            text = entry.read_text()
            self.assertEqual(entry, Path(folder) / "applications" / "app.youcam.YouCam.desktop")
            self.assertIn("--toggle-recording", text)
            launcher = text.split('Exec=', 1)[1].split('"')[1]
            self.assertTrue(Path(launcher).is_file(), launcher)
            self.assertGreater(icon.stat().st_size, 1000)
            system.uninstall()
            self.assertFalse(entry.exists() or icon.exists())


class RequirementTests(unittest.TestCase):
    def test_this_machine_has_everything(self):
        self.assertEqual(missing_requirements(), [])


if __name__ == "__main__":
    unittest.main()
