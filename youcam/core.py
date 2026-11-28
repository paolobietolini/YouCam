"""Recording logic shared by the capture, encoding and interface layers."""
import math
from array import array
from dataclasses import dataclass
from enum import Enum

from .geometry import Rect

SAMPLE_RATE = 48000


class RecordingFailure(Exception):
    pass


class RecordingPhase(Enum):
    IDLE = "idle"
    STARTING = "starting"
    RECORDING = "recording"
    PAUSED = "paused"
    FINISHING = "finishing"

    @property
    def busy(self):
        return self is not RecordingPhase.IDLE


@dataclass(frozen=True)
class ScreenInfo:
    id: str                 # stable across sessions
    name: str
    geometry: Rect          # desktop coordinates
    available: Rect         # without panels and docks
    scale: float


@dataclass(frozen=True)
class RecordingTarget:
    screen_id: str
    rect: Rect              # screen-local logical coordinates
    scale: float
    name: str

    @classmethod
    def full_screen(cls, screen):
        return cls(screen.id, Rect(0, 0, screen.geometry.width, screen.geometry.height),
                   screen.scale, screen.name)

    @classmethod
    def region(cls, screen, selection):
        """Target for a selection given in desktop coordinates."""
        local = selection.translated(-screen.geometry.x, -screen.geometry.y)
        return cls(screen.id, local, screen.scale,
                   f"{int(local.width)} × {int(local.height)} on {screen.name}")

    @property
    def pixel_size(self):
        """Movie dimensions: even, and no larger than 4096 for the encoder."""
        factor = min(self.scale, 4096 / max(self.rect.width, self.rect.height))
        return tuple(max(2, math.floor(v * factor / 2) * 2)
                     for v in (self.rect.width, self.rect.height))


@dataclass(frozen=True)
class RecordingArea:
    mode: str = "wholeScreen"
    screen_id: str = None
    target: RecordingTarget = None

    @classmethod
    def whole_screen(cls):
        return cls()

    @classmethod
    def display(cls, screen_id):
        return cls("display", screen_id)

    @classmethod
    def region(cls, target):
        return cls("region", target.screen_id, target)


def crop_margins(rect, screen_size, frame_size):
    """(left, top, right, bottom) pixels to remove from a captured screen frame."""
    def axis(start, length, screen_length, frame_length):
        factor = frame_length / screen_length
        low = max(0, min(frame_length - 2, round(start * factor)))
        high = max(low + 2, min(frame_length, round((start + length) * factor)))
        return low, frame_length - high

    left, right = axis(rect.x, rect.width, screen_size[0], frame_size[0])
    top, bottom = axis(rect.y, rect.height, screen_size[1], frame_size[1])
    return left, top, right, bottom


class RecordingTimeline:
    """A shared host-clock timeline keeps screen and microphone samples in sync.
    Pause intervals also reject late-arriving samples captured during a pause."""

    def __init__(self, origin=None):
        self.origin = origin
        self.paused_at = None
        self.pauses = []

    def pause(self, time):
        if self.paused_at is None:
            self.paused_at = time

    def resume(self, time):
        if self.paused_at is not None:
            self.pauses.append((self.paused_at, max(self.paused_at, time)))
            self.paused_at = None

    def presentation_time(self, host_time):
        if self.origin is None or host_time < self.origin:
            return None
        if self.paused_at is not None and host_time >= self.paused_at:
            return None
        removed = 0.0
        for start, end in self.pauses:
            if start <= host_time < end:
                return None
            if host_time >= end:
                removed += max(0, end - max(start, self.origin))
        return max(0, host_time - self.origin - removed)

    def duration(self, host_time):
        if self.origin is None:
            return 0.0
        end = host_time if self.paused_at is None else min(host_time, self.paused_at)
        removed = sum(max(0, min(end, stop) - max(self.origin, start)) for start, stop in self.pauses)
        return max(0, end - self.origin - removed)


@dataclass
class AudioLevel:
    peak: float = 0.0
    clipped: bool = False

    @property
    def decibels(self):
        return max(-60.0, 20 * math.log10(self.peak)) if self.peak > 0 else -60.0


def apply_gain(samples, gain):
    """Apply software gain to an array('f') in place and measure the result."""
    cleaned = [s if math.isfinite(s) else 0.0 for s in samples]
    if not cleaned:
        return AudioLevel()
    source_peak = max(map(abs, cleaned))
    peak = source_peak * gain
    clipped = source_peak >= 0.999 or peak >= 0.999
    samples[:] = array("f", [max(-1.0, min(1.0, s * gain)) for s in cleaned])
    return AudioLevel(peak, clipped)


_MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()


def next_path(directory, date):
    """A new recording path that never overwrites an existing movie."""
    stamp = f"{date.day:02d}{_MONTHS[date.month - 1]}-{date:%H.%M.%S}"
    name = f"YouCam-Recording-{stamp}"
    path = directory / f"{name}.mov"
    suffix = 2
    while path.exists():
        path = directory / f"{name}-{suffix}.mov"
        suffix += 1
    return path
