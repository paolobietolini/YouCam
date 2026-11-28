"""Saved settings, stored as JSON (the counterpart of macOS UserDefaults)."""
import json
import math
import os
from pathlib import Path

from .core import RecordingArea, RecordingFailure, RecordingTarget
from .geometry import MINIMUM_AREA, Rect


def default_path():
    base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base) / "youcam" / "settings.json"


class Preferences:
    def __init__(self, path=None):
        """path=None keeps settings in memory only."""
        self.path = path
        self.values = {}
        if path is not None:
            try:
                data = json.loads(Path(path).read_text())
                if isinstance(data, dict):
                    self.values = data
            except (OSError, ValueError):
                pass

    def get(self, key, default=None):
        return self.values.get(key, default)

    def number(self, key, default):
        value = self.values.get(key)
        if isinstance(value, (int, float)) and math.isfinite(value):
            return value
        return default

    def set(self, key, value):
        self.update({key: value})

    def update(self, values):
        self.values.update(values)
        if self.path is None:
            return
        path = Path(self.path)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.with_suffix(".tmp")
            temporary.write_text(json.dumps(self.values, indent=2))
            temporary.replace(path)
        except OSError as error:
            print(f"YouCam: settings could not be saved: {error}")

    def recording_directory(self, default):
        """The folder chosen for recordings, or default() if none was chosen."""
        chosen = self.get("recordingFolder")
        if not isinstance(chosen, str) or not chosen:
            return default()
        path = Path(chosen)
        if not path.is_dir() or not os.access(path, os.W_OK | os.X_OK):
            raise RecordingFailure(f"Movies cannot be saved in “{path}”. Reconnect that folder, "
                                   "or choose another with Save Recordings To…")
        return path

    def save_area(self, area):
        saved = {"mode": area.mode}
        if area.mode != "wholeScreen":
            saved["screen"] = area.screen_id
        if area.mode == "region":
            r = area.target.rect
            saved["rect"] = [r.x, r.y, r.width, r.height]
        self.set("recordingArea", saved)

    def load_area(self, screens):
        """The saved area, or Whole Screen if it no longer fits the attached displays.
        Loading never erases a selection for a temporarily missing display."""
        whole = RecordingArea.whole_screen()
        saved = self.get("recordingArea")
        if not isinstance(saved, dict) or saved.get("mode") not in ("display", "region"):
            return whole
        screen = next((s for s in screens if s.id == saved.get("screen")), None)
        if screen is None:
            return whole
        if saved["mode"] == "display":
            return RecordingArea.display(screen.id)
        values = saved.get("rect")
        if not (isinstance(values, list) and len(values) == 4
                and all(isinstance(v, (int, float)) and math.isfinite(v) for v in values)):
            return whole
        rect = Rect(*values)
        local = Rect(0, 0, screen.geometry.width, screen.geometry.height)
        if rect.width < MINIMUM_AREA or rect.height < MINIMUM_AREA or not local.contains(rect):
            return whole
        return RecordingArea.region(RecordingTarget.region(
            screen, rect.translated(screen.geometry.x, screen.geometry.y)))
