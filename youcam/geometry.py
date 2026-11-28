"""Overlay and recording-area geometry. Coordinates have their origin at the top left."""
import math
from dataclasses import dataclass
from enum import Enum

MINIMUM_WIDTH = 120
MAXIMUM_WIDTH = 960
MINIMUM_AREA = 40


@dataclass(frozen=True)
class Rect:
    x: float
    y: float
    width: float
    height: float

    @property
    def right(self):
        return self.x + self.width

    @property
    def bottom(self):
        return self.y + self.height

    def contains(self, other):
        return (other.x >= self.x and other.y >= self.y
                and other.right <= self.right and other.bottom <= self.bottom)

    def intersection_area(self, other):
        width = min(self.right, other.right) - max(self.x, other.x)
        height = min(self.bottom, other.bottom) - max(self.y, other.y)
        return max(0, width) * max(0, height)

    def translated(self, dx, dy):
        return Rect(self.x + dx, self.y + dy, self.width, self.height)


class CameraShape(Enum):
    CIRCLE = "circle"
    SQUARE = "square"
    RECTANGLE = "rectangle"

    @property
    def title(self):
        return {"circle": "Circle", "square": "Square", "rectangle": "Rectangle (16:9)"}[self.value]

    @property
    def aspect_ratio(self):
        return 16 / 9 if self is CameraShape.RECTANGLE else 1


def size(width, shape, screen):
    limit = min(MAXIMUM_WIDTH, screen.width, screen.height * shape.aspect_ratio)
    if not math.isfinite(width):
        width = 280
    width = min(max(width, MINIMUM_WIDTH), limit)
    return width, width / shape.aspect_ratio


def constrain(frame, screen):
    x = max(screen.x, min(frame.x, screen.right - frame.width))
    y = max(screen.y, min(frame.y, screen.bottom - frame.height))
    return Rect(x, y, frame.width, frame.height)


def resized(frame, width, shape, screen):
    """Keep the top-left corner still when changing size or aspect ratio."""
    new_width, new_height = size(width, shape, screen)
    return constrain(Rect(frame.x, frame.y, new_width, new_height), screen)


def initial(width, shape, screen):
    new_width, new_height = size(width, shape, screen)
    return constrain(Rect(screen.right - new_width - 32, screen.bottom - new_height - 32,
                          new_width, new_height), screen)


def restored(origin, width, shape, screens, primary):
    """Frame for a saved position, on whichever attached screen it overlaps most."""
    fallback = initial(width, shape, primary)
    try:
        x, y = (float(v) for v in origin)
    except (TypeError, ValueError):
        return fallback
    if not (math.isfinite(x) and math.isfinite(y)):
        return fallback
    frame = Rect(x, y, *size(width, shape, primary))
    destination = max(screens, key=frame.intersection_area, default=None)
    if destination is None or frame.intersection_area(destination) <= 0:
        return fallback
    return resized(frame, width, shape, destination)


class Corner(Enum):
    TOP_LEFT = "Top left"
    TOP_RIGHT = "Top right"
    BOTTOM_LEFT = "Bottom left"
    BOTTOM_RIGHT = "Bottom right"

    @property
    def is_left(self):
        return self in (Corner.TOP_LEFT, Corner.BOTTOM_LEFT)

    @property
    def is_top(self):
        return self in (Corner.TOP_LEFT, Corner.TOP_RIGHT)

    def point(self, rect):
        return (rect.x if self.is_left else rect.right, rect.y if self.is_top else rect.bottom)

    def resized(self, rect, point, screen, scale):
        """Drag this corner to point: the opposite corner stays fixed, the area stays
        on its display and at least 40 points wide, and moving edges align to pixels."""
        def align(value, origin):
            return origin + math.floor((value - origin) * scale + 0.5) / scale

        x, y = align(point[0], screen.x), align(point[1], screen.y)
        left = max(screen.x, min(rect.right - MINIMUM_AREA, x)) if self.is_left else rect.x
        right = rect.right if self.is_left else min(screen.right, max(rect.x + MINIMUM_AREA, x))
        top = max(screen.y, min(rect.bottom - MINIMUM_AREA, y)) if self.is_top else rect.y
        bottom = rect.bottom if self.is_top else min(screen.bottom, max(rect.y + MINIMUM_AREA, y))
        return Rect(left, top, right - left, bottom - top)
